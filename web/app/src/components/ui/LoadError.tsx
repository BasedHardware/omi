import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface LoadErrorProps {
  /** What the person was looking for, as it starts the sentence: "Folders". */
  what: string;
  onRetry: () => void;
  retrying?: boolean;
  className?: string;
}

/**
 * Shown when a read failed, in place of an empty state: we do not know that there is
 * nothing. Rows already on screen stay beside it.
 */
export function LoadError({ what, onRetry, retrying, className }: LoadErrorProps) {
  return (
    <div
      role="alert"
      className={cn(
        'flex items-center justify-between gap-3 rounded-section border border-stroke p-4 text-sm text-text-secondary',
        className,
      )}
    >
      <span>{what} couldn’t load. Try again.</span>
      <Button variant="ghost" size="sm" disabled={retrying} onClick={() => onRetry()}>
        Retry
      </Button>
    </div>
  );
}
