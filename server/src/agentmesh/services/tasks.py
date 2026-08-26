"""Task scheduler: shared work queue with dependencies and readiness.

Semantics:

- Tasks: ``todo -> in_progress -> done | failed | cancelled``. "Blocked" is
  derived, never stored: a todo task with any dependency not done.
- ``claim_next`` hands an agent the highest-priority ready task (FIFO
  tiebreak). Claims run under a per-project advisory lock, so two agents can
  never claim the same task — no duplicate work by construction.
- Completing a task re-evaluates its dependents: each one that just became
  fully unblocked gets a ``task.ready`` event — dependent work resumes
  without any human prompting.
- Failed tasks keep their dependents blocked and can be re-claimed
  explicitly (retry). Crashed agents' in-progress tasks are released back to
  todo by disconnect/reaper, mirroring lock recovery.
- Dependencies are declared only at creation, so cycles cannot form.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from agentmesh.db.models import Task, utcnow
from agentmesh.db.repositories import AgentRepository, ProjectRepository, TaskRepository
from agentmesh.domain import EventType, TaskStatus
from agentmesh.services.events import EventBus
from agentmesh.services.exceptions import ConflictError, ForbiddenError, NotFoundError

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TaskView:
    task: Task
    depends_on: list[uuid.UUID]
    blocked: bool
    # Dependencies not yet done (empty when unblocked).
    waiting_on: list[uuid.UUID]


class TaskService:
    def __init__(self, session: AsyncSession, events: EventBus | None = None) -> None:
        self._tasks = TaskRepository(session)
        self._agents = AgentRepository(session)
        self._projects = ProjectRepository(session)
        self._events = events

    # -- commands ---------------------------------------------------------

    async def create(
        self,
        *,
        project_id: str,
        title: str,
        description: str,
        priority: int,
        depends_on: list[uuid.UUID],
        created_by: uuid.UUID | None,
    ) -> TaskView:
        if await self._projects.get(project_id) is None:
            raise NotFoundError(f"project '{project_id}' not found")
        if created_by is not None and await self._agents.get(created_by) is None:
            raise NotFoundError(f"agent '{created_by}' not found")

        await self._tasks.serialize_project(project_id)
        dep_ids = list(dict.fromkeys(depends_on))  # dedupe, keep order
        dep_statuses = await self._tasks.statuses(dep_ids)
        for dep_id in dep_ids:
            if dep_id not in dep_statuses:
                raise NotFoundError(f"dependency task '{dep_id}' not found")
        deps = [await self._tasks.get(d) for d in dep_ids]
        if any(d.project_id != project_id for d in deps if d is not None):
            raise ConflictError("dependencies must belong to the same project")

        task = await self._tasks.add(
            Task(
                project_id=project_id,
                title=title,
                description=description,
                priority=priority,
                created_by=created_by,
            ),
            dep_ids,
        )
        await self._emit(
            EventType.TASK_CREATED,
            task,
            created_by,
            dependencies=len(dep_ids),
        )
        logger.info("task created: %s '%s' (prio %d)", task.id, title, priority)
        return await self._view(task)

    async def claim(self, task_id: uuid.UUID, agent_id: uuid.UUID) -> TaskView:
        """Claim a specific task. Retrying a failed task is allowed."""
        task = await self._get(task_id)
        await self._require_agent(agent_id, task.project_id)
        await self._tasks.serialize_project(task.project_id)

        if task.status not in (TaskStatus.TODO, TaskStatus.FAILED):
            raise ConflictError(f"task is {task.status}; only todo/failed can be claimed")
        view = await self._view(task)
        if view.blocked:
            raise ConflictError("task is blocked by unfinished dependencies")
        return await self._start(task, agent_id)

    async def claim_next(self, project_id: str, agent_id: uuid.UUID) -> TaskView | None:
        """Highest-priority ready task, or None when nothing is claimable."""
        await self._require_agent(agent_id, project_id)
        await self._tasks.serialize_project(project_id)

        todo = await self._tasks.list_by_project(project_id, TaskStatus.TODO)
        for task in todo:  # already priority-desc, created-asc
            view = await self._view(task)
            if not view.blocked:
                return await self._start(task, agent_id)
        return None

    async def complete(
        self, task_id: uuid.UUID, agent_id: uuid.UUID, summary: str | None
    ) -> TaskView:
        task = await self._finish(task_id, agent_id, TaskStatus.DONE, summary)
        await self._emit(EventType.TASK_FINISHED, task, agent_id)
        await self._propagate_readiness(task)
        return await self._view(task)

    async def fail(
        self, task_id: uuid.UUID, agent_id: uuid.UUID, reason: str | None
    ) -> TaskView:
        task = await self._finish(task_id, agent_id, TaskStatus.FAILED, reason)
        await self._emit(EventType.TASK_FAILED, task, agent_id, reason=reason)
        return await self._view(task)

    async def release(self, task_id: uuid.UUID, agent_id: uuid.UUID) -> TaskView:
        """Give a claimed task back to the queue."""
        task = await self._get(task_id)
        await self._tasks.serialize_project(task.project_id)
        if task.status != TaskStatus.IN_PROGRESS or task.assigned_to != agent_id:
            raise ConflictError("only the assignee of an in-progress task can release it")
        task.status = TaskStatus.TODO
        task.assigned_to = None
        task.started_at = None
        await self._emit(EventType.TASK_RELEASED, task, agent_id, reason="released")
        return await self._view(task)

    async def cancel(self, task_id: uuid.UUID, agent_id: uuid.UUID) -> TaskView:
        task = await self._get(task_id)
        await self._require_agent(agent_id, task.project_id)
        await self._tasks.serialize_project(task.project_id)
        if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
            raise ConflictError(f"task is already {task.status}")
        task.status = TaskStatus.CANCELLED
        task.assigned_to = None
        task.finished_at = utcnow()
        await self._emit(EventType.TASK_CANCELLED, task, agent_id)
        return await self._view(task)

    async def release_all_for_agent(self, agent_id: uuid.UUID) -> int:
        """Crash/disconnect path: unassign every in-progress task."""
        tasks = await self._tasks.list_in_progress_for_agent(agent_id)
        for project_id in sorted({t.project_id for t in tasks}):
            await self._tasks.serialize_project(project_id)
        for task in tasks:
            task.status = TaskStatus.TODO
            task.assigned_to = None
            task.started_at = None
            await self._emit(EventType.TASK_RELEASED, task, agent_id, reason="disconnected")
        if tasks:
            logger.info("released %d task(s) for agent %s", len(tasks), agent_id)
        return len(tasks)

    # -- queries ----------------------------------------------------------

    async def get_task(self, task_id: uuid.UUID) -> TaskView:
        return await self._view(await self._get(task_id))

    async def list_tasks(
        self, project_id: str, status: str | None = None
    ) -> list[TaskView]:
        if await self._projects.get(project_id) is None:
            raise NotFoundError(f"project '{project_id}' not found")
        tasks = await self._tasks.list_by_project(project_id, status)
        return await self._views(tasks)

    # -- internals --------------------------------------------------------

    async def _get(self, task_id: uuid.UUID) -> Task:
        task = await self._tasks.get(task_id)
        if task is None:
            raise NotFoundError(f"task '{task_id}' not found")
        return task

    async def _require_agent(self, agent_id: uuid.UUID, project_id: str) -> None:
        agent = await self._agents.get(agent_id)
        if agent is None:
            raise NotFoundError(f"agent '{agent_id}' not found")
        if agent.project_id != project_id:
            raise ForbiddenError("agent does not belong to this project")

    async def _start(self, task: Task, agent_id: uuid.UUID) -> TaskView:
        task.status = TaskStatus.IN_PROGRESS
        task.assigned_to = agent_id
        task.started_at = utcnow()
        task.finished_at = None
        await self._emit(EventType.TASK_STARTED, task, agent_id)
        logger.info("task claimed: %s by %s", task.id, agent_id)
        return await self._view(task)

    async def _finish(
        self, task_id: uuid.UUID, agent_id: uuid.UUID, status: TaskStatus, summary: str | None
    ) -> Task:
        task = await self._get(task_id)
        await self._tasks.serialize_project(task.project_id)
        if task.status != TaskStatus.IN_PROGRESS:
            raise ConflictError("only an in-progress task can be finished")
        if task.assigned_to != agent_id:
            raise ForbiddenError("only the assignee can finish a task")
        task.status = status
        task.summary = summary
        task.finished_at = utcnow()
        return task

    async def _propagate_readiness(self, completed: Task) -> None:
        """Notify dependents that just became fully unblocked."""
        for dependent in await self._tasks.dependents_of(completed.id):
            if dependent.status != TaskStatus.TODO:
                continue
            view = await self._view(dependent)
            if not view.blocked:
                await self._emit(EventType.TASK_READY, dependent, None)
                logger.info("task ready: %s '%s'", dependent.id, dependent.title)

    async def _view(self, task: Task) -> TaskView:
        return (await self._views([task]))[0]

    async def _views(self, tasks: list[Task]) -> list[TaskView]:
        deps_map = await self._tasks.dependencies_for([t.id for t in tasks])
        all_dep_ids = [d for deps in deps_map.values() for d in deps]
        dep_statuses = await self._tasks.statuses(all_dep_ids)

        views: list[TaskView] = []
        for task in tasks:
            deps = deps_map.get(task.id, [])
            waiting = [d for d in deps if dep_statuses.get(d) != TaskStatus.DONE]
            views.append(
                TaskView(
                    task=task,
                    depends_on=deps,
                    blocked=task.status == TaskStatus.TODO and bool(waiting),
                    waiting_on=waiting,
                )
            )
        return views

    async def _emit(
        self, type: EventType, task: Task, agent_id: uuid.UUID | None, **extra: object
    ) -> None:
        if self._events:
            await self._events.publish(
                type=type,
                project_id=task.project_id,
                agent_id=agent_id,
                payload={
                    "task_id": str(task.id),
                    "title": task.title,
                    "priority": task.priority,
                    **extra,
                },
            )
