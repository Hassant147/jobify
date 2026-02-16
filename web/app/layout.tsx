import type { Metadata } from "next";
import Link from "next/link";
import { IBM_Plex_Mono, Space_Grotesk } from "next/font/google";

import "./globals.css";

const fontSans = Space_Grotesk({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const fontMono = IBM_Plex_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  weight: ["400", "500"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "PakGov Jobs Search",
  description: "Search Pakistani government jobs with fast filters and facets.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={`${fontSans.variable} ${fontMono.variable} font-sans text-ink antialiased`}>
        <div className="mx-auto flex min-h-screen w-full max-w-7xl flex-col px-4 py-6 sm:px-8 sm:py-8">
          <header className="mb-8 rounded-2xl border border-ink/10 bg-white/80 p-6 shadow-soft backdrop-blur">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <p className="font-mono text-xs uppercase tracking-[0.24em] text-mint">PakGov-Jobs-AI</p>
                <h1 className="mt-2 text-2xl font-semibold sm:text-3xl">Public Job Search</h1>
                <p className="mt-2 max-w-3xl text-sm text-ink/70 sm:text-base">
                  Search and filter government jobs from one place. Results update quickly as filters change.
                </p>
              </div>
              <nav className="flex gap-2">
                <Link
                  href="/"
                  className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint"
                >
                  Search
                </Link>
                <Link
                  href="/saved-searches"
                  className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint"
                >
                  Saved Searches
                </Link>
              </nav>
            </div>
          </header>
          <main className="pb-12">{children}</main>
        </div>
      </body>
    </html>
  );
}
