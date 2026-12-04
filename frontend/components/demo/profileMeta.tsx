import type { DemoProfile } from "@/lib/api";

export type Tier = DemoProfile["subscription_tier"];

export const TIER_BADGE: Record<Tier, string> = {
  standard: "bg-stone-200/70 text-stone-700 dark:bg-stone-400/15 dark:text-stone-300",
  gold: "bg-amber-100 text-amber-800 dark:bg-amber-400/15 dark:text-amber-300",
  elite: "bg-[#ecdcc6] text-[#5a3d22] dark:bg-[#d1a26b]/15 dark:text-[#e6c194]",
};

export const TIER_AVATAR: Record<Tier, string> = {
  standard: "from-stone-400 to-stone-600",
  gold: "from-amber-300 to-orange-500",
  elite: "from-[#8a5a32] to-[#3f2a17]",
};

/** What each synthetic profile is set up to demonstrate (mirrors data/seed/fixtures.json). */
export const SCENARIO: Record<string, string> = {
  "alex-gold": "Eligible return with a refund quote",
  "jordan-standard": "Return window just exceeded",
  "morgan-gold-expired": "Gold, but the agreement expired",
  "taylor-elite": "Delayed shipment and a missing ETA",
  "casey-elite": "Elite 90-day window, size out of stock",
  "sam-standard": "Damaged item, escalated to a human",
  "riley-gold-suspended": "Suspended agreement, return fee applies",
  "quinn-gold": "Final-sale and customised items",
  "jamie-standard": "Marked delivered but never received",
  "drew-gold": "Vague request that needs clarifying",
  "avery-gold": "Boundary dates, tax and open returns",
  "parker-gold-no-contract": "Gold without an agreement on file",
};

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

export function Avatar({ name, tier, size = 40 }: { name: string; tier?: Tier; size?: number }) {
  return (
    <span
      aria-hidden
      className={`inline-flex shrink-0 items-center justify-center rounded-full bg-linear-to-br font-semibold text-white ${
        TIER_AVATAR[tier ?? "standard"]
      }`}
      style={{ width: size, height: size, fontSize: Math.round(size * 0.36) }}
    >
      {initials(name)}
    </span>
  );
}
