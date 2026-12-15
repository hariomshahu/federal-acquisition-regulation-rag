import { Show, SignIn, UserButton } from "@clerk/nextjs";
import { Chat } from "@/components/chat";
import { HowItWorks } from "@/components/how";

export const instant = false;

export default function Page() {
  return (
    <>
      <Show when="signed-out">
        <main className="gate">
          <img className="gate-mark" src="/farcompass.svg" alt="" width={64} height={64} />
          <p className="mark">FARCompass</p>
          <p className="gate-line">Sign in to ask a question about the regulation.</p>
          <HowItWorks />
          <SignIn routing="hash" fallbackRedirectUrl="/" />
        </main>
      </Show>
      <Show when="signed-in">
        <Chat account={<UserButton />} />
      </Show>
    </>
  );
}
