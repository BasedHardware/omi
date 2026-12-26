import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface LoadErrorProps {
  /** What the person was looking for, as it ends the sentence: "your folders". */
  what: string;
  /** A second sentence, only when what is still on screen would mislead without it. */
  note?: string;
  onRetry: () => void;
  retrying?: boolean;
  className?: string;
}

/**
 * One quiet line shown when a read failed, in place of an empty state: we do not know that
 * there is nothing. Rows already on screen stay beside it.
 */
export function LoadError({ what, note, onRetry, retrying, className }: LoadErrorProps) {
  return (
    <div
      role="alert"
      className={cn(
        'flex items-center justify-between gap-3 text-sm text-text-secondary',
        className,
      )}
    >
      <span>
        Couldn’t load {what}
        {note && `. ${note}`}
      </span>
      <Button
        variant="ghost"
        size="sm"
        className="-mr-3"
        disabled={retrying}
        onClick={() => onRetry()}
      >
        Retry
      </Button>
    </div>
  );
}
