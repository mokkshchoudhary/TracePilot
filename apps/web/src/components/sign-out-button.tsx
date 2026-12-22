"use client";
import { csrfHeader } from "@/lib/csrf";
import { useRouter } from "next/navigation";
export function SignOutButton() {
  const router = useRouter();
  return (
    <button
      className="quiet-button"
      onClick={async () => {
        await fetch("/api/tp/v1/auth/logout", {
          method: "POST",
          headers: csrfHeader(document.cookie),
        });
        router.push("/login");
        router.refresh();
      }}
    >
      Sign out
    </button>
  );
}
