"use client";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import * as Tooltip from "@radix-ui/react-tooltip";
import {
  Activity,
  ChevronRight,
  Database,
  ExternalLink,
  FileBarChart2,
  FileSpreadsheet,
  FlaskConical,
  Gauge,
  LayoutDashboard,
  Layers,
  LogOut,
  Search,
  Settings,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { WorkspaceSwitcher } from "@/components/dashboard/workspace-switcher";
import { useCurrentUser } from "@/hooks/use-dashboard";
import { MENU_CONTENT, MENU_ITEM } from "@/components/ui/primitives";
import { signOut } from "@/lib/supabase";
import { cn } from "@/lib/utils";
import { useAuth } from "@/stores/auth-store";
import { usePrefsStore } from "@/stores/prefs-store";
import { useUiStore } from "@/stores/ui-store";

type NavItem = {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  external?: boolean;
};

const APP_NAV: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", description: "Forecast overview", icon: LayoutDashboard },
  { href: "/series", label: "Series", description: "Triage by value at risk", icon: Layers },
  { href: "/datasets", label: "Data", description: "Files you have uploaded", icon: FileSpreadsheet },
  { href: "/reports", label: "Reports", description: "Runs and exports", icon: FileBarChart2 },
  { href: "/scenarios", label: "Scenarios", description: "What-if, compare and monitor", icon: FlaskConical },
  { href: "/connectors", label: "Connectors", description: "Data sources", icon: Database },
  { href: "/usage", label: "LLM Usage", description: "Tokens and cost", icon: Activity },
  { href: "/account", label: "Account", description: "You, and who else may sign in", icon: UserRound },
  { href: "/settings", label: "Settings", description: "Theme and providers", icon: Settings },
];

const MONITORING_URL = process.env.NEXT_PUBLIC_GRAFANA_URL?.trim() ?? "";

const MONITORING: NavItem | null = /^https?:\/\//i.test(MONITORING_URL)
  ? {
      href: MONITORING_URL,
      label: "Monitoring",
      description: "Logs, live runs and people, in Grafana",
      icon: Gauge,
      external: true,
    }
  : null;

export type AppSection =
  | "dashboard"
  | "series"
  | "datasets"
  | "reports"
  | "scenarios"
  | "connectors"
  | "usage"
  | "account"
  | "settings";

const RAIL_WIDTH = { expanded: "w-rail", collapsed: "w-[60px]" } as const;

const LABEL_FADE = {
  hidden: "opacity-0 duration-100",
  shown: "opacity-100 delay-150 duration-150",
} as const;

function labelFade(collapsed: boolean): string {
  return cn(
    "transition-opacity ease-out motion-reduce:transition-none motion-reduce:delay-0",
    collapsed ? cn(LABEL_FADE.hidden, "pointer-events-none select-none") : LABEL_FADE.shown,
  );
}

function isActive(pathname: string, href: string): boolean {
  return href === "/dashboard" ? pathname === "/dashboard" : pathname.startsWith(href);
}

function useSidebarShortcut(): void {
  const toggleSidebar = usePrefsStore((state) => state.toggleSidebar);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "[" || event.metaKey || event.ctrlKey || event.altKey) return;

      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true']")) return;

      event.preventDefault();
      toggleSidebar();
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [toggleSidebar]);
}

export function AppSidebar() {
  const collapsed = usePrefsStore((state) => state.sidebarCollapsed);
  const toggleSidebar = usePrefsStore((state) => state.toggleSidebar);
  useSidebarShortcut();

  return (
    <aside
      id="app-navigation"
      aria-label="Primary navigation"
      data-collapsed={collapsed ? "" : undefined}
      className={cn(
        "hidden shrink-0 flex-col overflow-hidden border-r border-border bg-surface/95 backdrop-blur-xl lg:flex",
        "transition-[width] duration-200 ease-out motion-reduce:transition-none",
        collapsed ? RAIL_WIDTH.collapsed : RAIL_WIDTH.expanded,
      )}
    >
      <AppSidebarBody collapsed={collapsed} onToggle={toggleSidebar} />
    </aside>
  );
}

function NavLink({
  item,
  active,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  collapsed: boolean;
  onNavigate: () => void;
}) {
  const Icon = item.icon;
  const className = cn(
    "group relative flex h-10 items-center rounded-button px-2.5",
    "transition-colors duration-fast",
    active
      ? "bg-accent text-on-accent"
      : "text-text-secondary hover:bg-surface-muted/60 hover:text-text-primary",
  );
  const content = (
    <>
      <Icon
        className={cn(
          "h-4 w-4 shrink-0 transition-colors duration-fast",
          active ? "text-on-accent" : "text-text-muted group-hover:text-text-secondary",
        )}
        aria-hidden
      />

      <span
        aria-hidden={collapsed || undefined}
        className={cn(
          "absolute left-[38px] right-2.5 flex items-center gap-1.5 truncate text-body font-medium",
          labelFade(collapsed),
        )}
      >
        {item.label}
        {item.external ? <ExternalLink className="size-3 shrink-0 text-text-muted" aria-hidden /> : null}
      </span>
    </>
  );

  const link = item.external ? (
    <a
      href={item.href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onNavigate}
      aria-label={`${item.label} (opens in a new tab)`}
      className={className}
    >
      {content}
    </a>
  ) : (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      aria-label={item.label}
      className={className}
    >
      {content}
    </Link>
  );

  return (
    <li>
      <Tooltip.Root>
        <Tooltip.Trigger asChild>{link}</Tooltip.Trigger>
        {collapsed ? (
          <Tooltip.Portal>
            <Tooltip.Content
              side="right"

              sideOffset={16}
              className="z-50 rounded-card border border-border bg-surface px-2.5 py-1.5 shadow-popover"
            >
              <p className="text-meta font-medium text-text-primary">{item.label}</p>
              <p className="text-caption text-text-muted">{item.description}</p>
            </Tooltip.Content>
          </Tooltip.Portal>
        ) : null}
      </Tooltip.Root>
    </li>
  );
}

function AccountMenu({ collapsed }: { collapsed: boolean }) {
  const { user, configured } = useAuth();
  if (!configured || !user) return null;

  const label = user.name || user.email;

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label={`Account: ${label}`}
          title={user.email}
          className={cn(
            "group relative flex h-12 w-full items-center rounded-button px-2.5 text-left",
            "text-text-secondary transition-colors duration-fast hover:bg-surface-muted/60 hover:text-text-primary",
          )}
        >
          {user.picture ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={user.picture}
              alt=""
              className="-ml-0.5 size-5 shrink-0 rounded-full object-cover"
              referrerPolicy="no-referrer"
            />
          ) : (
            <UserRound className="size-4 shrink-0 text-text-muted" aria-hidden />
          )}

          <span
            aria-hidden={collapsed || undefined}
            className={cn(
              "absolute left-[40px] right-2.5 top-1/2 -translate-y-1/2",
              labelFade(collapsed),
            )}
          >
            <span className="block truncate text-body font-medium text-text-primary">{label}</span>
            {user.name ? (
              <span className="block truncate text-caption text-text-muted">{user.email}</span>
            ) : null}
          </span>
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content side="top" align="start" sideOffset={8} className={MENU_CONTENT}>
          <div className="px-2 py-1.5">
            <p className="truncate text-meta text-text-primary">{label}</p>
            {user.name ? <p className="truncate text-caption text-text-muted">{user.email}</p> : null}
          </div>
          <DropdownMenu.Separator className="my-1 h-px bg-border" />
          <DropdownMenu.Item asChild className={MENU_ITEM}>
            <Link href="/account">
              <UserRound className="h-3.5 w-3.5 text-text-muted" aria-hidden />
              Account
            </Link>
          </DropdownMenu.Item>
          <DropdownMenu.Item
            className={MENU_ITEM}
            onSelect={() => {
              void signOut().then(() => window.location.assign("/signin"));
            }}
          >
            <LogOut className="h-3.5 w-3.5 text-text-muted" aria-hidden />
            Sign out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function AppSidebarBody({
  collapsed = false,
  onToggle,
}: {
  collapsed?: boolean;
  onToggle?: () => void;
}) {
  const pathname = usePathname();
  const closeRail = useUiStore((state) => state.closeRail);
  const setCommandOpen = useUiStore((state) => state.setCommandOpen);
  const { data: me } = useCurrentUser();
  const monitoring = MONITORING && (me?.is_admin || me?.authenticated === false) ? MONITORING : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col pb-3">

      <div className="relative flex h-11 shrink-0 items-end px-3 pb-1.5">
        <p
          aria-hidden={collapsed || undefined}
          className={cn(
            "absolute bottom-1.5 left-3 right-10 truncate",
            "eyebrow",
            labelFade(collapsed),
          )}
        >
          Workspace
        </p>

        {onToggle ? (
          <button
            type="button"
            onClick={onToggle}
            aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
            aria-expanded={!collapsed}
            aria-controls="app-navigation"
            className={cn(
              "flex h-7 w-7 shrink-0 items-center justify-center text-text-muted",
              "transition-colors duration-fast hover:bg-surface-muted hover:text-text-primary",
              collapsed ? "mx-auto" : "ml-auto",
            )}
          >
            <ChevronRight
              className={cn(
                "h-4 w-4 transition-transform duration-200 ease-out",
                "motion-reduce:transition-none",
                collapsed ? "" : "rotate-180",
              )}
              aria-hidden
            />
          </button>
        ) : null}
      </div>

      {!collapsed ? <WorkspaceSwitcher /> : null}

      <div className="px-3 pb-3 pt-2">
        <button
          type="button"
          aria-label="Search commands"
          title="Search commands (Ctrl / ⌘ K)"
          onClick={() => { closeRail(); setCommandOpen(true); }}
          className={cn("flex h-10 w-full items-center gap-2 rounded-button border border-border bg-canvas text-text-muted transition-colors hover:border-accent-border hover:text-text-primary", collapsed ? "justify-center" : "px-2.5")}
        >
          <Search className="size-4 shrink-0" aria-hidden />
          {!collapsed ? <><span className="text-meta">Quick search</span><span className="ml-auto text-caption" aria-hidden>⌘ / Ctrl K</span></> : null}
        </button>
      </div>
      <nav className="min-h-0 flex-1 overflow-y-auto px-3" aria-label="Application sections">
        <ul className="space-y-1">
          {APP_NAV.slice(0, 6).map((item) => (
            <NavLink
              key={item.href}
              item={item}
              active={isActive(pathname, item.href)}
              collapsed={collapsed}
              onNavigate={closeRail}
            />
          ))}
        </ul>
        <div className="mb-1.5 mt-4 border-t border-border pt-3">
          {!collapsed ? <p className="eyebrow px-2.5">Manage workspace</p> : null}
        </div>
        <ul className="space-y-1">
          {APP_NAV.slice(6).map((item) => (
            <NavLink
              key={item.href}
              item={item}
              active={isActive(pathname, item.href)}
              collapsed={collapsed}
              onNavigate={closeRail}
            />
          ))}
          {monitoring ? (
            <NavLink item={monitoring} active={false} collapsed={collapsed} onNavigate={closeRail} />
          ) : null}
        </ul>
      </nav>

      <div className="shrink-0 border-t border-border px-3 pt-2">
        <AccountMenu collapsed={collapsed} />
      </div>
    </div>
  );
}
