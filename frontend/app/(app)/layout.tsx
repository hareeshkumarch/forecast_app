import { GeistMono } from "geist/font/mono";
import type { ReactNode } from "react";

import { Providers } from "../providers";

// Everything the signed-in app needs and the landing page does not: the query client, the
// tooltip provider, the workspace state and the mono face. Declaring them here keeps them out
// of the landing page's bundle and stops the mono font being preloaded there.
//
// Dialogs and menus are drawn outside this subtree, so the font variable is set on the root
// element rather than on a wrapper they would not sit inside.
const MONO_VARIABLE = `:root{--font-geist-mono:${GeistMono.style.fontFamily}}`;

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <style dangerouslySetInnerHTML={{ __html: MONO_VARIABLE }} />
      <Providers>{children}</Providers>
    </>
  );
}
