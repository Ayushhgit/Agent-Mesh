import { cn } from "@/lib/utils";
import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";

/* Rectangular state tag. Color is meaning: it only ever encodes status. */
const tagVariants = cva("tag", {
  variants: {
    variant: {
      neutral: "border-line text-muted",
      live: "border-live/40 bg-live-soft text-live",
      busy: "border-busy/40 bg-busy/10 text-busy",
      waiting: "border-waiting/40 bg-waiting/10 text-waiting",
      contention: "border-contention/40 bg-contention/10 text-contention",
      offline: "border-line text-offline",
    },
  },
  defaultVariants: { variant: "neutral" },
});

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof tagVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(tagVariants({ variant }), className)} {...props} />;
}
