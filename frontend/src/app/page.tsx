export default function Home() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center p-8">
      <div className="text-center space-y-4">
        <h1 className="text-4xl font-bold text-primary">
          Dental Agent
        </h1>
        <p className="text-lg text-muted-foreground">
          Voice-First Clinical Documentation System
        </p>
        <div className="flex gap-3 justify-center pt-4">
          <span className="inline-flex items-center rounded-md bg-secondary px-3 py-1 text-sm text-secondary-foreground">
            Phase 1 — Infrastructure
          </span>
        </div>
      </div>
    </main>
  );
}
