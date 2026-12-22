import { Shell } from "@/components/shell";
import { PromptDetail } from "@/components/prompts-experiments";
export const instant = false;
export default function PromptDetailPage() {
  return (
    <Shell page="prompts">
      <PromptDetail />
    </Shell>
  );
}
