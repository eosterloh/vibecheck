import { mkdir, readFile, writeFile } from "fs/promises";
import path from "path";

export type CaseDetail = {
  id: string;
  answer: string;
  contexts: string[];
  reasoning: string;
  delta: string;
};

export type RunRow = {
  id: number;
  repo: string;
  verdict: string;
  infra: boolean;
  summary: string;
  scorecard: string;
  cases: CaseDetail[];
};

export type BlockedRow = {
  id: number;
  repo: string;
  reason: string;
  ask: string;
  resolved: boolean;
};

export type SecretRow = { name: string; ciphertext: string };

type Snapshot = {
  runs: RunRow[];
  blocked: BlockedRow[];
  secrets: SecretRow[];
};

const empty = (): Snapshot => ({ runs: [], blocked: [], secrets: [] });

export class FileStore {
  constructor(private file: string) {}

  private async read(): Promise<Snapshot> {
    try {
      return JSON.parse(await readFile(this.file, "utf8")) as Snapshot;
    } catch {
      return empty();
    }
  }

  private async write(data: Snapshot): Promise<void> {
    await mkdir(path.dirname(this.file), { recursive: true });
    await writeFile(this.file, JSON.stringify(data, null, 2));
  }

  async runs(): Promise<RunRow[]> {
    return (await this.read()).runs;
  }

  async run(id: number): Promise<RunRow | null> {
    return (await this.read()).runs.find((item) => item.id === id) ?? null;
  }

  async addRun(row: RunRow): Promise<void> {
    const data = await this.read();
    data.runs = [row, ...data.runs.filter((item) => item.id !== row.id)];
    await this.write(data);
  }

  async inbox(): Promise<BlockedRow[]> {
    return (await this.read()).blocked.filter((item) => !item.resolved);
  }

  async addBlocked(row: BlockedRow): Promise<void> {
    const data = await this.read();
    data.blocked.push(row);
    await this.write(data);
  }

  async secrets(): Promise<SecretRow[]> {
    return (await this.read()).secrets.map((item) => ({ name: item.name, ciphertext: item.ciphertext }));
  }

  async putSecret(name: string, ciphertext: string): Promise<void> {
    const data = await this.read();
    data.secrets = data.secrets.filter((item) => item.name !== name);
    data.secrets.push({ name, ciphertext });
    await this.write(data);
  }
}

export function storePath(): string {
  return process.env.DASHBOARD_DATA ?? path.join(process.cwd(), ".dashboard-data", "store.json");
}

export function getStore(): FileStore {
  return new FileStore(storePath());
}
