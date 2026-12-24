import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TestPilot AI — Autonomous QA + API Testing Agent",
  description:
    "Explore a web app, generate UI + API tests, approve them, run them, and get screenshot-backed bug reports.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
