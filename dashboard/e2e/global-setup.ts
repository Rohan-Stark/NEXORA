import { seedCluster, type Seeded } from "./seed";

let seeded: Seeded | undefined;

export default async function globalSetup(): Promise<() => Promise<void>> {
  seeded = await seedCluster();
  return async () => {
    seeded?.stop();
  };
}
