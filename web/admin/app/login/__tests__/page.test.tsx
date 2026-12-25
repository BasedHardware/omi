import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import LoginPage from "../page";

const signIn = vi.hoisted(() => ({ google: vi.fn(), email: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: null, isAdmin: false, loading: false }),
}));
vi.mock("@/lib/firebase/client", () => ({
  getFirebaseAuth: () => "local auth",
}));
vi.mock("firebase/auth", () => ({
  GoogleAuthProvider: class {},
  signInWithPopup: signIn.google,
  signInWithEmailAndPassword: signIn.email,
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("prevents concurrent sign-ins and lets the user recover from a cancelled popup", async () => {
  let cancel!: () => void;
  signIn.google.mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        cancel = () => reject(new Error("raw provider detail"));
      })
  );
  render(<LoginPage />);
  const google = screen.getByRole("button", {
    name: "Sign in with Google",
  }) as HTMLButtonElement;
  const email = screen.getByRole("button", {
    name: "Sign in with Email",
  }) as HTMLButtonElement;
  fireEvent.click(google);
  expect(google.disabled && email.disabled).toBe(true);
  cancel();
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Google sign-in"
  );
  await waitFor(() => expect(google.disabled || email.disabled).toBe(false));
  expect(signIn.google).toHaveBeenCalledTimes(1);
  expect(signIn.email).not.toHaveBeenCalled();
});

it("retains the form for retry and keeps raw provider details out of the error", async () => {
  signIn.email.mockRejectedValueOnce(new Error("raw provider detail"));
  render(<LoginPage />);
  const email = screen.getByLabelText("Email") as HTMLInputElement;
  const password = screen.getByLabelText("Password");
  fireEvent.change(email, { target: { value: "admin@example.test" } });
  fireEvent.change(password, { target: { value: "synthetic" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in with Email" }));
  expect((await screen.findByRole("alert")).textContent).not.toContain(
    "raw provider detail"
  );
  expect(email.value).toBe("admin@example.test");
  expect(signIn.email).toHaveBeenCalledExactlyOnceWith(
    "local auth",
    "admin@example.test",
    "synthetic"
  );
  expect(signIn.google).not.toHaveBeenCalled();
});
