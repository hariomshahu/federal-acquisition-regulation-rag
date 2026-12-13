import { Show, SignIn, UserButton } from "@clerk/nextjs";
import { Chat } from "@/components/chat";

export const instant = false;

export default function Page() {
  return (
    <>
      <Show when="signed-out">
        <main className="gate">
          <p className="mark">FAR</p>
          <p className="gate-line">Sign in to ask a question about the regulation.</p>
          <SignIn />
        </main>
      </Show>
      <Show when="signed-in">
        <header className="bar">
          <p className="mark">FAR</p>
          <UserButton />
        </header>
        <Chat />
      </Show>
    </>
  );
}
