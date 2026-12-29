import { AuthProvider, useAuth } from '@/components/auth/AuthProvider';
import { RecordingProvider, RecordingController } from '@/components/recording';
import { ToastProvider } from '@/components/ui/Toast';
import { PublicBuildCanary } from '@/components/public-build-canary';

/** Recording and toasts end with the sign-in they belong to. */
function SessionProviders({ children }: { children: React.ReactNode }) {
  const { endedSignIns } = useAuth();
  return (
    <RecordingProvider key={endedSignIns}>
      <ToastProvider>
        <RecordingController />
        {children}
      </ToastProvider>
    </RecordingProvider>
  );
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <div className="dark w-full overflow-x-hidden bg-bg-primary font-body text-text-primary antialiased">
        <PublicBuildCanary />
        <AuthProvider>
          <SessionProviders>{children}</SessionProviders>
        </AuthProvider>
      </div>
    </>
  );
}
