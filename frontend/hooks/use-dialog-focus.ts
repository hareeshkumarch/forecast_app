import { useRef } from "react";

export function useDialogFocus() {
  const opener = useRef<HTMLElement | null>(null);

  return {
    onOpenAutoFocus() {
      const active = document.activeElement;
      if (active instanceof HTMLElement) {
        const menuTrigger = active.closest('[role="menu"]')?.getAttribute("aria-labelledby");
        opener.current = (menuTrigger ? document.getElementById(menuTrigger) : null) ?? active;
      }
    },
    onCloseAutoFocus(event: Event) {
      event.preventDefault();
      if (document.activeElement && document.activeElement !== document.body) return;

      const target = opener.current;
      if (target?.isConnected && target !== document.body) {
        target.focus({ preventScroll: true });
        if (document.activeElement === target) return;
      }

      const main = document.getElementById("main-content");
      if (main) {
        if (!main.hasAttribute("tabindex")) main.tabIndex = -1;
        main.focus({ preventScroll: true });
      }
    },
  };
}
