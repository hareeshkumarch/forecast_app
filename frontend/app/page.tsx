import type { Viewport } from "next";

import { Landing } from "@/components/marketing/landing";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0e0e10",
};

export default function Page() {
  return <Landing />;
}
