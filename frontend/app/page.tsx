import { VoicePanel } from "@/components/voice/VoicePanel";

export default function Home() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 px-4 py-10 sm:px-6">
      <header className="flex items-baseline justify-between">
        <div>
          <p className="text-sm font-semibold tracking-tight">SoleStreet</p>
          <h1 className="text-2xl font-semibold tracking-tight">AI support</h1>
        </div>
        <span className="rounded-full bg-subtle px-3 py-1 text-xs text-muted">
          Demo · synthetic data
        </span>
      </header>
      <VoicePanel />
    </div>
  );
}
