// A connector's target name is its protocol ("gspro"), with "-2", "-3" for
// further simulators on the same protocol ("gspro-2").

const DISPLAY_NAMES: Record<string, string> = {
  gspro: 'GSPro',
  opengolfsim: 'OpenGolfSim',
  partee: 'PAR-TEE',
};

/** "gspro" -> "GSPro", "gspro-2" -> "GSPro 2"; an unknown target is shown as it is. */
export function simTargetLabel(target: string): string {
  const match = /^(.+)-(\d+)$/.exec(target);
  const protocol = match ? match[1] : target;
  const label = DISPLAY_NAMES[protocol];
  if (!label) return target;
  return match ? `${label} ${match[2]}` : label;
}

/** The protocol's own name, without the number: "gspro-2" -> "GSPro". */
export function simProtocolLabel(target: string): string {
  const match = /^(.+)-(\d+)$/.exec(target);
  const protocol = match ? match[1] : target;
  return DISPLAY_NAMES[protocol] ?? target;
}

/**
 * Names for a row of connectors. Two that would read the same (two Open-Birdie
 * games, say) get their port, so each pill says which one it is.
 */
export function simDisplayNames(
  statuses: { target: string; peer?: string; place?: string; port?: number }[]
): string[] {
  // Where it runs says the most ("Mac", "Pi"): the same game can run in two places.
  const names = statuses.map((s) => s.place || s.peer || simTargetLabel(s.target));
  const count = new Map<string, number>();
  for (const name of names) count.set(name, (count.get(name) ?? 0) + 1);
  return names.map((name, index) => {
    const port = statuses[index].port;
    return (count.get(name) ?? 0) > 1 && port ? `${name} :${port}` : name;
  });
}

/**
 * Where shots are going right now, for one line on the Live screen: the places of
 * the connected simulators ("Mac"), or '' when none is connected. A stand-in (the
 * launch monitor's own game) is fed, and so named, only while no other is connected.
 */
export function simsReceiving(
  statuses: { target: string; state: string; peer?: string; place?: string; port?: number; fallback?: boolean }[]
): string {
  const names = simDisplayNames(statuses);
  const connected = statuses.map((s, index) => ({ s, name: names[index] })).filter((x) => x.s.state === 'connected');
  const main = connected.filter((x) => !x.s.fallback);
  return (main.length ? main : connected).map((x) => x.name).join(' + ');
}
