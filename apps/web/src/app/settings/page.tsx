import { Shell } from "@/components/shell";
import { SettingsPanel } from "@/components/settings-panel";
export const instant = false;
export default function SettingsPage() {
  return (
    <Shell page="Settings" next="/settings">
      <div className="page-heading">
        <div>
          <div className="eyebrow">WORKSPACE › ACCESS AND SECURITY</div>
          <h1>Settings</h1>
          <p>Manage organisations, project access, keys and audit history.</p>
        </div>
      </div>
      <SettingsPanel />
    </Shell>
  );
}
