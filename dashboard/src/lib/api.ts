import type { ProjectSummary, WorldState } from "./types";

async function get<T>(url: string): Promise<T> {
  const resp = await fetch(url);
  if (!resp.ok) {
    throw new Error(`${resp.status} ${resp.statusText} for ${url}`);
  }
  return resp.json() as Promise<T>;
}

export const fetchProjects = () => get<ProjectSummary[]>("/api/v1/projects");

export const fetchWorldState = (projectId: string) =>
  get<WorldState>(`/api/v1/projects/${encodeURIComponent(projectId)}/state`);
