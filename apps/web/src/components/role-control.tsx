export function RoleControl({
  role,
  permission,
  children,
}: {
  role: string;
  permission: "owner" | "developer";
  children: React.ReactNode;
}) {
  return role === "owner" || (permission === "developer" && role === "developer") ? (
    <>{children}</>
  ) : null;
}
