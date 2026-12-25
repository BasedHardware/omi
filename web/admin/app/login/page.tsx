"use client";

import React, { Suspense, useEffect, useState } from "react";
import {
  GoogleAuthProvider,
  signInWithPopup,
  signInWithEmailAndPassword,
} from "firebase/auth";
import { getFirebaseAuth } from "@/lib/firebase/client";
import { useAuth } from "@/components/auth-provider";
import { useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
} from "@/components/ui/card";
import Image from "next/image";
import { Chrome } from "lucide-react";

// Simple spinner placeholder
const Spinner = () => (
  <div className="mx-auto h-8 w-8 animate-spin rounded-full border-b-2 border-primary"></div>
);

const LoadingScreen = ({ message }: { message: string }) => (
  <div className="admin-workspace flex min-h-screen flex-col items-center justify-center gap-4 bg-background text-sm text-muted-foreground">
    <Spinner />
    <p>{message}</p>
  </div>
);

function LoginPageContent() {
  const { user, isAdmin, loading } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  const error = searchParams?.get("error");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [emailLoading, setEmailLoading] = useState(false);
  const [signInError, setSignInError] = useState("");

  const [googleLoading, setGoogleLoading] = useState(false);
  const busy = emailLoading || googleLoading;
  const handleSignIn = async () => {
    setSignInError("");
    setGoogleLoading(true);
    const provider = new GoogleAuthProvider();
    try {
      await signInWithPopup(getFirebaseAuth(), provider);
    } catch {
      setSignInError(
        "Google sign-in didn’t finish. Allow pop-ups and try again."
      );
    } finally {
      setGoogleLoading(false);
    }
  };

  const handleEmailSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setEmailLoading(true);
    setSignInError("");
    try {
      await signInWithEmailAndPassword(getFirebaseAuth(), email, password);
    } catch {
      setSignInError(
        "Sign-in failed. Check your email and password, then try again."
      );
    } finally {
      setEmailLoading(false);
    }
  };

  useEffect(() => {
    // If user is loaded, authenticated, and admin, redirect to home
    if (!loading && user && isAdmin) {
      router.push("/");
    }
  }, [user, isAdmin, loading, router]);

  // Show loading state
  if (loading) {
    return <LoadingScreen message="Loading session..." />;
  }

  // If user is logged in but redirect hasn't happened yet (or failed admin check),
  // show a checking authorization state.
  if (user && !isAdmin) {
    return <LoadingScreen message="Checking authorization..." />;
  }

  // If not logged in, show the login card
  if (!user) {
    return (
      <div className="admin-workspace flex min-h-screen items-center justify-center bg-background p-4 text-foreground">
        <Card className="w-full max-w-sm shadow-sm">
          <CardHeader className="items-center text-center">
            <Image
              src="/images/omi.png"
              width={48}
              height={48}
              alt=""
              className="mb-3 rounded-2xl bg-black"
            />
            <h1 className="text-2xl font-semibold tracking-tight">Omi Admin</h1>
            <CardDescription>
              Sign in with your authorized team account.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="space-y-4">
              {error === "unauthorized" && (
                <p
                  role="alert"
                  className="text-center text-sm text-destructive"
                >
                  Access denied. Your account is not authorized.
                </p>
              )}
              {error === "check_failed" && (
                <p
                  role="alert"
                  className="text-center text-sm text-destructive"
                >
                  Authorization check failed. Please try again.
                </p>
              )}
              <Button disabled={busy} onClick={handleSignIn} className="w-full">
                <Chrome className="mr-2 h-4 w-4" />{" "}
                {googleLoading ? "Signing in..." : "Sign in with Google"}
              </Button>
              <div className="flex items-center gap-3">
                <Separator className="flex-1" />
                <span className="text-xs uppercase text-muted-foreground">
                  or
                </span>
                <Separator className="flex-1" />
              </div>
              {signInError && (
                <p
                  role="alert"
                  className="text-center text-sm text-destructive"
                >
                  {signInError}
                </p>
              )}
              <form onSubmit={handleEmailSignIn} className="space-y-3">
                <div className="space-y-1">
                  <Label htmlFor="email">Email</Label>
                  <Input
                    id="email"
                    type="email"
                    autoComplete="username"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    required
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="password">Password</Label>
                  <Input
                    id="password"
                    type="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                </div>
                <Button
                  type="submit"
                  variant="outline"
                  className="w-full"
                  disabled={busy}
                >
                  {emailLoading ? "Signing in..." : "Sign in with Email"}
                </Button>
              </form>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  // Fallback shouldn't normally be reached if logic above is correct
  return <LoadingScreen message="Redirecting..." />;
}

export default function LoginPage() {
  return (
    <Suspense fallback={<LoadingScreen message="Loading session..." />}>
      <LoginPageContent />
    </Suspense>
  );
}
