"use client";

import Link from "next/link";
import { useState, type ComponentProps } from "react";

type AppLinkProps = Omit<ComponentProps<typeof Link>, "prefetch">;

// A link from the landing page into the signed-in app. Left to itself a link is prefetched as
// soon as it is on screen, and for these that means every visitor downloads the app's shell,
// its sign-in client and its second font just for having looked at the page. Prefetching
// starts when the visitor reaches for the link instead, which is still ahead of the click.
export function AppLink({ onPointerEnter, onFocus, ...props }: AppLinkProps) {
  const [wanted, setWanted] = useState(false);

  return (
    <Link
      {...props}
      prefetch={wanted ? null : false}
      onPointerEnter={(event) => {
        setWanted(true);
        onPointerEnter?.(event);
      }}
      onFocus={(event) => {
        setWanted(true);
        onFocus?.(event);
      }}
    />
  );
}
