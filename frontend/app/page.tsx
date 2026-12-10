import type { Viewport } from "next";

import { Landing } from "@/components/marketing/landing";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0c0c0e",
};

export default function Page() {
  return <Landing />;
}
