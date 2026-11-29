import { AppShell } from "@/components/app-shell";
import { PlayerHostProvider } from "@/components/player-host";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  // The player lives above the routes so a minimised video keeps playing while
  // you move between pages.
  return (
    <PlayerHostProvider>
      <AppShell>{children}</AppShell>
    </PlayerHostProvider>
  );
}
