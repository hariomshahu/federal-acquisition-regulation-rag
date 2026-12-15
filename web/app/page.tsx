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
          <p className="gate-line">
            Answers questions about the Federal Acquisition Regulation in a few sentences. Each statement cites the paragraph it comes from.
          </p>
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
