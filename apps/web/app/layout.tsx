import type { Metadata } from "next";
import { headers } from "next/headers";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { Providers } from "@/components/providers";

const sans = Geist({ subsets: ["latin"], variable: "--font-sans", display: "swap" });
const mono = Geist_Mono({ subsets: ["latin"], variable: "--font-mono", display: "swap" });

export const metadata: Metadata = {
  title: {
    default: "Cloudway — Your cloud workspace",
    template: "%s | Cloudway",
  },
  description:
    "Securely connect, index, browse, stream, and download files from your cloud storage.",
};

// Applies the stored appearance before first paint so the page never flashes.
// Dark is the default.
const themeScript = `(function(){var d=document.documentElement;try{var t=localStorage.getItem("cloudway-theme");d.dataset.theme=t==="light"?"light":"dark";d.dataset.density=localStorage.getItem("cloudway-density")==="compact"?"compact":"comfortable"}catch(e){d.dataset.theme="dark";d.dataset.density="comfortable"}})();`;

export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  const nonce = process.env.CLOUDWAY_STRICT_CSP === "1"
    ? (await headers()).get("x-cloudway-nonce") ?? undefined
    : undefined;
  return (
    // The inline script above rewrites data-theme before React hydrates, so the
    // server's value deliberately may differ from the client's stored theme.
    <html
      lang="en"
      data-theme="dark"
      suppressHydrationWarning
      className={`${sans.variable} ${mono.variable}`}
    >
      <head>
        <script nonce={nonce} dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
