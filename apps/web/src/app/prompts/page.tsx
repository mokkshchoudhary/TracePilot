import { Shell } from "@/components/shell";
import { PromptList } from "@/components/prompts-experiments";
export const instant = false;
export default function PromptsPage() {
  return (
    <Shell page="prompts">
      <PromptList />
    </Shell>
  );
}
