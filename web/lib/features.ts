// Product areas that are switched on at build time. RadAI is a radiologist reading tool; community screening
// (symptoms and coughs on a phone) is parked for Phase 2 and comes back with NEXT_PUBLIC_FEATURE_SCREENING=1
// (the API also needs FEATURES=screening).
export const SCREENING = process.env.NEXT_PUBLIC_FEATURE_SCREENING === "1";
