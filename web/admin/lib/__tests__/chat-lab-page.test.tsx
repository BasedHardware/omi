import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { SWRConfig } from "swr";

const state = vi.hoisted(() => ({
  // POST replies by action; a missing one is refused.
  replies: {} as Record<string, unknown>,
  posts: [] as { action: string; body: any }[],
  questionsFail: false,
  toastError: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: { error: state.toastError } }));
vi.mock("@/hooks/useAuthToken", () => {
  const authenticatedFetcher = async ([url]: [string]) => {
    if (url.endsWith("/prompts"))
      return {
        versions: [
          {
            id: "v1",
            name: "Version 1",
            floating_prefix: "Prefix",
            prompt_text: "Prompt",
          },
        ],
      };
    if (url.endsWith("/questions")) {
      if (state.questionsFail) throw new Error("down");
      return {
        questions: [{ id: "q1", text: "What next?", context_type: "tasks" }],
      };
    }
    return { weeks: [], total_up: 0, total_down: 0 };
  };
  const post = async (url: string, init: { body: string }) => {
    const action = url.split("/").pop()!;
    state.posts.push({ action, body: JSON.parse(init.body) });
    const reply = state.replies[action];
    return {
      ok: reply !== undefined,
      status: reply === undefined ? 500 : 200,
      json: async () => reply ?? { error: `${action} refused` },
    };
  };
  vi.stubGlobal("fetch", post);
  return {
    authenticatedFetcher,
    useAuthToken: () => ({ token: "t", loading: false }),
    useAuthFetch: () => ({ token: "t", fetchWithAuth: post }),
  };
});

import ChatLabPage from "@/app/(protected)/dashboard/chat-lab/page";

const click = (name: RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
async function open() {
  render(
    createElement(
      SWRConfig,
      { value: { provider: () => new Map(), dedupingInterval: 0 } },
      createElement(ChatLabPage)
    )
  );
  await screen.findByText("What next?");
  await waitFor(() =>
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Main Prompt").value
    ).toBe("Prompt")
  );
}

beforeEach(() => {
  state.replies = {};
  state.posts = [];
  state.questionsFail = false;
  state.toastError.mockReset();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  );
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(cleanup);

describe("Chat Lab", () => {
  it("sends the question the evaluate API asks for and shows the answer", async () => {
    state.replies.evaluate = { response: "Do the dishes", ai_score: 4 };
    await open();
    click(/run all questions/i);
    await screen.findByText("Do the dishes");
    expect(state.posts[0].body).toMatchObject({
      question: "What next?",
      version_id: "v1",
      prompt_text: "Prompt",
    });
  });

  it("does not file results for edited text under the saved version", async () => {
    state.replies.evaluate = { response: "Do the dishes", ai_score: 4 };
    await open();
    fireEvent.change(screen.getByLabelText("Main Prompt"), {
      target: { value: "Prompt, edited" },
    });
    click(/run all questions/i);
    await screen.findByText("Do the dishes");
    expect(state.posts[0].body).not.toHaveProperty("version_id");
    expect(screen.getByText("Unsaved edits")).toBeTruthy();
  });

  it("sends scored results in the shape the generate API asks for", async () => {
    state.replies.evaluate = { response: "Do the dishes", ai_score: 4 };
    state.replies.generate = { prompt_text: "Better", floating_prefix: "" };
    await open();
    click(/run all questions/i);
    await screen.findByText("Do the dishes");
    click(/generate next version/i);
    await waitFor(() =>
      expect(
        screen.getByLabelText<HTMLTextAreaElement>("Main Prompt").value
      ).toBe("Better")
    );
    const { body } = state.posts.find((p) => p.action === "generate")!;
    expect(body.current_prompt).toBe("Prefix\n\nPrompt");
    expect(body.evaluations).toEqual([
      { question: "What next?", response: "Do the dishes", ai_score: 4 },
    ]);
  });

  it("shows every refused action", async () => {
    await open();
    click(/run all questions/i);
    await screen.findByText(/evaluate refused/);

    click(/generate next version/i);
    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith("generate refused")
    );

    state.questionsFail = true;
    click(/refresh from firestore/i);
    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith(
        "Failed to refresh questions"
      )
    );
    expect(screen.getByText("What next?")).toBeTruthy();

    click(/save as new version/i);
    const name = await screen.findByPlaceholderText(/v3-concise/i);
    fireEvent.change(name, { target: { value: "Two" } });
    click(/^save$/i);
    await waitFor(() =>
      expect(state.toastError).toHaveBeenCalledWith("prompts refused")
    );
    // The dialog stays open with the typed name.
    expect((name as HTMLInputElement).value).toBe("Two");
  });
});
