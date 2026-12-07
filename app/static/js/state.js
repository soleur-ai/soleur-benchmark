// Shared state of the interface. ES modules cannot reassign a variable imported from another module, so the values
// that several modules change live here: read and write them as state.cat, state.curTab…
export const state = {
  launcher: "./start.sh", // command that starts the app on this PC (start.bat on Windows), from /api/health
  curTab: "new", // tab shown now ("new", "campaigns"…)
  cat: null, // catalog of models, harnesses and prompts (/api/catalog)
  openCamp: null, // campaign open in the Campaigns drawer
  detailDismissed: false, // the user closed that drawer by hand
  hist: [], // durations of past runs on this PC (/api/durations), for time estimates
  scRep: {}, // Compare › Answers: try shown for each answer column
  crit: null, // department labels (/api/criteria)
};
