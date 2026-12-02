"use client";

import { Check, X } from "lucide-react";
import { usePatchClip } from "@/lib/queries";
import { REJECT_REASONS, type Clip, type Decision, type RejectReason } from "@/lib/types";
import { Button } from "../ui/Button";
import { cn } from "../ui/cn";
import { useToast } from "../ui/Toast";

/** Approve / reject toggles. Clicking the active one sets the clip back to pending.
 *  A rejected clip shows "Why?" chips: the answer teaches the AI what this reviewer does not want. */
export function DecisionButtons({ clip, size = "sm" }: { clip: Clip; size?: "sm" | "md" }) {
  const patch = usePatchClip();
  const toast = useToast();
  const set = (d: Decision) =>
    patch.mutate({ id: clip.id, patch: { decision: clip.decision === d ? "pending" : d } }, { onError: toast.error });
  const why = (r: RejectReason) =>
    patch.mutate({ id: clip.id, patch: { reject_reason: clip.reject_reason === r ? "" : r } }, { onError: toast.error });

  return (
    <div className="grid gap-2">
      <div className="flex gap-1.5">
        <Button size={size} variant={clip.decision === "approved" ? "success" : "outline"} disabled={patch.isPending}
          aria-pressed={clip.decision === "approved"} onClick={() => set("approved")}>
          <Check size={14} /> Approve
        </Button>
        <Button size={size} variant={clip.decision === "rejected" ? "danger" : "outline"} disabled={patch.isPending}
          aria-pressed={clip.decision === "rejected"} onClick={() => set("rejected")}>
          <X size={14} /> Reject
        </Button>
      </div>
      {clip.decision === "rejected" && (
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Why was it rejected?">
          <span className="text-xs text-muted-foreground">Why?</span>
          {REJECT_REASONS.map((r) => (
            <button key={r.value} type="button" disabled={patch.isPending} aria-pressed={clip.reject_reason === r.value}
              onClick={() => why(r.value)}
              className={cn("rounded-full border px-2 py-0.5 text-xs transition",
                clip.reject_reason === r.value ? "border-destructive/40 bg-destructive/10 text-destructive" : "text-muted-foreground hover:bg-muted")}>
              {r.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
