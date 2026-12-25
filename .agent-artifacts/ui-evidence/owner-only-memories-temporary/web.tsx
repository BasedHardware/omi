// Hermetic fixture: the real Memories page and hook over invented rows. render-web.ts replaces the API and sign-in.
import React from "react";
import { createRoot } from "react-dom/client";
import { ChatProvider } from "@/components/chat/ChatContext";
import { MemoriesPage } from "@/components/memories/MemoriesPage";

createRoot(document.getElementById("root")!).render(
  <div className="bg-bg-primary font-body text-text-primary dark h-screen antialiased">
    <ChatProvider>
      <MemoriesPage />
    </ChatProvider>
  </div>
);
