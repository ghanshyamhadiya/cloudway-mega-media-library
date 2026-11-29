import type { Metadata } from "next";
import { Geist, Geist_Mono, Instrument_Serif } from "next/font/google";
import "./globals.css";
import { Providers } from "@/components/providers";

const sans = Geist({ subsets: ["latin"], variable: "--font-sans", display: "swap" });
const mono = Geist_Mono({ subsets: ["latin"], variable: "--font-mono", display: "swap" });
// Titles and numerals: a cinema-title serif, used sparingly so it stays special.
const display = Instrument_Serif({
  subsets: ["latin"],
  weight: "400",
  style: ["normal", "italic"],
  variable: "--font-display",
  display: "swap",
});

export const metadata: Metadata = {
  title: {
    default: "Cloudway — Your cloud workspace",
    template: "%s | Cloudway",
  },
  description:
    "Securely connect, index, browse, stream, and download files from your cloud storage.",
};

// Applies the stored appearance before first paint so the page never flashes.
// Dark is the default: a screening room starts with the house lights down.
const themeScript = `(function(){var d=document.documentElement;try{var t=localStorage.getItem("cloudway-theme");d.dataset.theme=t==="light"?"light":"dark";d.dataset.density=localStorage.getItem("cloudway-density")==="compact"?"compact":"comfortable"}catch(e){d.dataset.theme="dark";d.dataset.density="comfortable"}})();`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // The inline script above rewrites data-theme before React hydrates, so the
    // server's value deliberately may differ from the client's stored theme.
    <html
      lang="en"
      data-theme="dark"
      suppressHydrationWarning
      className={`${sans.variable} ${mono.variable} ${display.variable}`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
