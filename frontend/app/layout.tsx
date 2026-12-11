import type { Metadata, Viewport } from "next";
import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import type { ReactNode } from "react";

import "./globals.css";
import { Providers } from "./providers";

const SITE_URL = process.env.NEXT_PUBLIC_SITE_URL;
const TITLE = "Forecast Hub";
const SHARE_TITLE = "Forecast Hub · Demand forecasting for teams that plan ahead";
const DESCRIPTION =
  "Demand forecasting for planners. Models compete on weeks they never saw, and every forecast is scored against what actually sold.";

export const metadata: Metadata = {
  ...(SITE_URL ? { metadataBase: new URL(SITE_URL) } : {}),
  title: TITLE,
  description: DESCRIPTION,
  openGraph: { type: "website", siteName: TITLE, title: SHARE_TITLE, description: DESCRIPTION },
  twitter: { card: "summary_large_image", title: SHARE_TITLE, description: DESCRIPTION },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0e0e10",
};

const THEME_BOOTSTRAP = `
(function () {
  try {
    var raw = localStorage.getItem("forecast_hub_prefs");
    var prefs = raw ? JSON.parse(raw) : {};
    var choice = prefs.theme === "light" || prefs.theme === "system" ? prefs.theme : "dark";
    var resolved = choice === "system"
      ? (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")
      : choice;
    document.documentElement.dataset.theme = resolved;
    document.documentElement.dataset.density = prefs.density === "compact" ? "compact" : "comfortable";
  } catch (error) {
    document.documentElement.dataset.theme = "dark";
    document.documentElement.dataset.density = "comfortable";
  }
})();
`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="en"
      className={`${GeistSans.variable} ${GeistMono.variable}`}
      suppressHydrationWarning
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP }} />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
