import { wilsonInterval } from "../../api/src/stats.js";

// One first response per browser and stable control-pair ID, across sessions.
// Store objective check results only. Ordinary preference disagreements carry no penalty.
export class Reputation {
  constructor(sql) {
    this.sql = sql;
    sql.exec("CREATE TABLE IF NOT EXISTS control_answers (device TEXT, pair TEXT, passed INTEGER NOT NULL, PRIMARY KEY(device, pair))");
  }
  record(device, pair, passed) {
    this.sql.exec("INSERT OR IGNORE INTO control_answers VALUES (?, ?, ?)", device, pair, Number(passed));
  }
  profile(device) {
    const { checks, passes } = this.sql.exec(
      "SELECT COUNT(*) AS checks, COALESCE(SUM(passed), 0) AS passes FROM control_answers WHERE device = ?", device
    ).one();
    const interval = wilsonInterval(passes, checks);
    // Pilot review threshold. Keep the evidence count and uncertainty visible.
    const review = checks >= 4 && interval[1] < 0.80;
    return { checks, passes, interval, review };
  }
}
