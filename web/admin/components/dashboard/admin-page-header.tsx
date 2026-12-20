import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface Props {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children?: ReactNode;
}

export function AdminPageHeader({
  title,
  description,
  actions,
  className,
  children,
}: Props) {
  return (
    <div
      className={cn(
        "flex min-w-0 flex-wrap items-start justify-between gap-x-8 gap-y-4",
        className
      )}
    >
      <div className="min-w-0 flex-auto basis-64">
        <h1 className="text-2xl font-semibold leading-tight tracking-tight text-foreground sm:text-3xl">
          {title}
        </h1>
        {description && (
          <div className="mt-1.5 max-w-prose text-sm leading-relaxed text-muted-foreground">
            {description}
          </div>
        )}
        {children}
      </div>
      {actions && (
        <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2 [&>*]:max-w-full">
          {actions}
        </div>
      )}
    </div>
  );
}
