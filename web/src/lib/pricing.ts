export type Price = { name: string; priceUsd: number; prRuns: number; budgetUsd: number };

export const prices: Price[] = [
  { name: "Free", priceUsd: 0, prRuns: 50, budgetUsd: 5 },
  { name: "Team", priceUsd: 49, prRuns: 500, budgetUsd: 100 },
  { name: "Scale", priceUsd: 199, prRuns: 5000, budgetUsd: 1000 },
];
