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
  description: "Ask a question about the Federal Acquisition Regulation. The answer cites the paragraph it comes from.",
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
