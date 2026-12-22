import { Shell } from "@/components/shell";
import { SettingsPanel } from "@/components/settings-panel";
import { apiGet } from "@/lib/server/api";
export const instant = false;
export default async function SettingsPage() {
  const me = await apiGet("/v1/auth/me");
  const demoMode = me.ok && me.data.email === "demo-viewer@example.invalid";
  return (
    <Shell page="Settings" next="/settings">
      <div className="page-heading">
        <div>
          <div className="eyebrow">WORKSPACE › ACCESS AND SECURITY</div>
          <h1>Settings</h1>
          <p>Manage organisations, project access, keys and audit history.</p>
        </div>
      </div>
      {demoMode ? (
        <p className="muted">Workspace settings are unavailable in the read-only demo.</p>
      ) : (
        <SettingsPanel />
      )}
    </Shell>
  );
}
