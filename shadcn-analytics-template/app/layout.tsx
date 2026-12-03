import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "shadcn Analytics Dashboard",
  description: "shadcn-style analytics dashboard with stat cards, interactive charts, and data tables.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
