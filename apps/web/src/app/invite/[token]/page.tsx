import { InviteClient } from "@/components/invite-client";
export const instant = false;
export default async function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  return <InviteClient token={(await params).token} />;
}
