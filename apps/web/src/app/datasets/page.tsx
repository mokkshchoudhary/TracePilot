import { Shell } from "@/components/shell";
import { DatasetList } from "@/components/evaluation-workspace";

export const instant = false;
export default function DatasetsPage() {
  return (
    <Shell page="datasets">
      {" "}
      <DatasetList />{" "}
    </Shell>
  );
}
