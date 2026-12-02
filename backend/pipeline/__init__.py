"""The clip pipeline as 13 steps. Each step is a function that reads and writes files in the stream
folder, reports progress, and skips work whose output already exists (so a job can resume)."""
