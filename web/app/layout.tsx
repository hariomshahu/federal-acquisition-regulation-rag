import type { Metadata } from "next";
import { ClerkProvider } from "@clerk/nextjs";
import { Literata, Public_Sans } from "next/font/google";
import "./globals.css";

const sans = Public_Sans({
  variable: "--font-sans",
  subsets: ["latin"],
});

const text = Literata({
  variable: "--font-text",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "FARCompass",
  description: "Answers questions about the Federal Acquisition Regulation with citations.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${sans.variable} ${text.variable}`}>
      <body>
        <ClerkProvider
          localization={{
            signIn: {
              start: {
                title: "Sign in to FARCompass",
                subtitle: "Sign in to ask a question.",
              },
            },
          }}
        >
          {children}
        </ClerkProvider>
      </body>
    </html>
  );
}
