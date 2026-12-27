import type { Metadata, Viewport } from "next";
import { ServiceWorkerRegister } from "@/components/ServiceWorkerRegister";
import "./globals.css";

export const metadata: Metadata = {
  title: "Krikbuzz Live — Real-Time AI Cricket Companion",
  description:
    "Live ball-by-ball cricket scoreboard, AI commentary, over predictions, fan chat, and grounded Ask the Match Q&A.",
  manifest: "/manifest.json",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "Krikbuzz Live",
  },
  icons: {
    icon: [
      { url: "/icons/icon.svg", type: "image/svg+xml" },
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
    ],
    apple: [{ url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
  },
};

export const viewport: Viewport = {
  themeColor: "#020811",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" data-theme="emerald" className="dark">
      <body className="antialiased selection:bg-emerald-500/30 selection:text-white">
        {/* 3D Atmospheric Glass Backdrop */}
        <div className="ambient-stage" aria-hidden="true">
          <div className="ambient-grid" />
          <div className="ambient-orb ambient-orb-1" />
          <div className="ambient-orb ambient-orb-2" />
          <div className="ambient-orb ambient-orb-3" />
        </div>
        <ServiceWorkerRegister />
        <div className="relative z-10">{children}</div>
      </body>
    </html>
  );
}
