import { cn } from "@/lib/utils";
import type { HTMLAttributes } from "react";

/** One section of the ops board. */
export function Bay({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <section className={cn("bay", className)} {...props} />;
}

export function BayHead({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("bay-head", className)} {...props} />;
}

/** Two-letter bay designator, the way boards label their bays. */
export function BayCode({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return <span aria-hidden className={cn("bay-code", className)} {...props} />;
}

export function BayLabel({ className, ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return <h2 className={cn("bay-label", className)} {...props} />;
}

/** Dotted leader between the label and its count. */
export function BayLead({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return <span aria-hidden className={cn("bay-lead", className)} {...props} />;
}

export function BayCount({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return <span className={cn("bay-count", className)} {...props} />;
}

export function BayBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("bay-body", className)} {...props} />;
}

export function BayEmpty({ className, ...props }: HTMLAttributes<HTMLParagraphElement>) {
  return <p className={cn("bay-empty", className)} {...props} />;
}
