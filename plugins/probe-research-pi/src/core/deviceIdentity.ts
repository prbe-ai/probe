/**
 * This computer's machine id as the CLI keeps it, read only (F1 D21): a port of the tap's
 * `agent/plugins/probe-tap/tap/device_identity.py`. pi never mints one (the CLI and the npx launcher's
 * `lib/device-identity.js` do): where they would mint, this answers null. A home copied or shared with another
 * machine holds that machine's id, so the witness rules apply: only this machine's file or its namespaced sibling.
 * `agent/tests/test_machine_slot_parity.py` holds the two to one answer on the same files.
 */

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync, constants, existsSync, fstatSync, openSync, readFileSync, readSync, realpathSync } from "node:fs";
import { homedir, hostname } from "node:os";
import { basename, dirname, extname, join, normalize, resolve } from "node:path";

import type { PathEnv } from "./paths.js";

/** `probe.foundation.request_identity.DEVICE_HEADER`: the machine id beside the key it was made for. */
export const DEVICE_HEADER = "X-Probe-Device";
export const DEVICE_FILENAME = "device.json";
/** The server's `^[A-Za-z0-9_-]{16,128}$` (`request_identity._DEVICE_INSTANCE_RE`). */
const DEVICE_ID_RE = /^[A-Za-z0-9_-]{16,128}$/;
/** `probe.foundation.identity.machine`: a machine id names ONE machine (not all zeros). */
const MACHINE_ID_RE = /^[0-9a-f]{32}$/;
const MACHINE_ID_FILES = ["/etc/machine-id", "/var/lib/dbus/machine-id"];
/** `probe.foundation.identity.environment`'s container signals (a cgroup path word names a runtime). */
const CGROUP_WORDS = ["kubepods", "crio", "libpod", "docker", "containerd", "lxc"];
const MAX_DEVICE_FILE_BYTES = 64 * 1024;
const WITNESS_HEX_LEN = 32;
const NAMESPACE_HEX_LEN = 12;

/** Kept only when found, as the CLI does: a kept failure would pin a long-lived pi to "no witness". */
let machineIdCache = "";
let isContainerCache: boolean | null = null;

/** The id the CLI's `device_instance_id()` answers on this machine without minting, else null. Never throws. */
export function loadDeviceInstanceId(env: PathEnv = process.env): string | null {
  try {
    const home = getHome(env);
    const path = getDeviceFile(env, home);
    const fingerprint = getHomeFingerprint(home);
    const witness = getMachineWitness(home);
    const canonical = readDeviceFile(path);
    const claimed = getClaimed(canonical, witness);
    if (claimed) return claimed;
    const namespaced = witness !== null ? getNamespaced(path, witness) : null;
    if (namespaced) {
      const sibling = getClaimed(readDeviceFile(namespaced), witness);
      if (sibling) return sibling;
    }
    const current = getOurs(canonical, witness, fingerprint);
    if (current) return current;
    if (!getValidId(canonical.device_instance_id)) return null;
    // Another machine's file on this home: only this machine's own sibling, never the other's id.
    return getOurs(readDeviceFile(namespaced ?? getNamespaced(path, fingerprint)), witness, fingerprint);
  } catch {
    return null;
  }
}

/** `{X-Probe-Device: <id>}`, or {} without an id: what goes beside every key pi sends. */
export function getDeviceHeaders(env: PathEnv = process.env): Record<string, string> {
  const device = loadDeviceInstanceId(env);
  return device ? { [DEVICE_HEADER]: device } : {};
}

/** `device_identity.get_device_file`: `PROBE_DEVICE_ID_PATH`, else beside an isolated `PROBE_CONFIG_PATH`, else the
 * state-dir file (or the one beside the default config, where only that one exists). */
export function getDeviceFile(env: PathEnv, home: string = getHome(env)): string {
  const override = env.PROBE_DEVICE_ID_PATH;
  if (override) return override;
  const defaultConfig = join(env.XDG_CONFIG_HOME || join(home, ".config"), "probe", "config.json");
  const configOverride = env.PROBE_CONFIG_PATH;
  if (configOverride && !isSamePath(expandHome(configOverride, home), defaultConfig)) {
    return join(dirname(configOverride), DEVICE_FILENAME);
  }
  const beside = join(dirname(configOverride ? expandHome(configOverride, home) : defaultConfig), DEVICE_FILENAME);
  const state = join(env.XDG_STATE_HOME || join(home, ".local", "state"), "probe", DEVICE_FILENAME);
  return !existsSync(state) && existsSync(beside) ? beside : state;
}

function getHome(env: PathEnv): string {
  const home = env.HOME || homedir();
  return home.length > 1 ? normalize(home).replace(/\/+$/, "") : home;
}

function expandHome(file: string, home: string): string {
  if (file === "~") return home;
  return file.startsWith("~/") ? join(home, file.slice(2)) : file;
}

/** Python's non-strict `os.path.realpath`: symlinks resolved as far as the path exists. */
function getRealPath(file: string): string {
  let head = resolve(file);
  const tail: string[] = [];
  for (;;) {
    try {
      return join(realpathSync(head), ...tail);
    } catch {}
    const parent = dirname(head);
    if (parent === head) return resolve(file);
    tail.unshift(basename(head));
    head = parent;
  }
}

function isSamePath(left: string, right: string): boolean {
  return getRealPath(left) === getRealPath(right);
}

function getValidId(value: unknown): string | null {
  return typeof value === "string" && DEVICE_ID_RE.test(value) ? value : null;
}

/** The id when the file records THIS machine's witness. */
function getClaimed(payload: Record<string, unknown>, witness: string | null): string | null {
  const value = getValidId(payload.device_instance_id);
  const recorded = payload.machine;
  if (value === null || witness === null || typeof recorded !== "string" || !recorded) return null;
  return recorded === witness ? value : null;
}

/** The id when this machine may claim it: by witness where the file has one, else by `home` (none = ours). */
function getOurs(payload: Record<string, unknown>, witness: string | null, fingerprint: string): string | null {
  const value = getValidId(payload.device_instance_id);
  if (value === null) return null;
  if (witness !== null && payload.machine) return getClaimed(payload, witness);
  const recorded = payload.home;
  if (recorded !== undefined && recorded !== null && recorded !== fingerprint) return null;
  return value;
}

function getNamespaced(path: string, witness: string): string {
  const digest = createHash("sha256").update(witness, "utf8").digest("hex").slice(0, NAMESPACE_HEX_LEN);
  const suffix = extname(path);
  return join(dirname(path), `${basename(path, suffix)}-${digest}${suffix}`);
}

/** The legacy witness, `<hostname>:<$HOME>`. */
function getHomeFingerprint(home: string): string {
  let host = "";
  try {
    host = hostname().split(".")[0].trim();
  } catch {}
  return `${host || "unknown-host"}:${home}`;
}

function getMachineWitness(home: string): string | null {
  const machine = loadMachineId();
  if (!machine) return null;
  const digest = createHash("sha256").update(`${machine}:${home}`, "utf8").digest("hex");
  return `m1:${digest.slice(0, WITNESS_HEX_LEN)}`;
}

function isUsableMachineId(value: string): boolean {
  return MACHINE_ID_RE.test(value) && value !== "0".repeat(32);
}

/** `/etc/machine-id` outside a container, the macOS hardware UUID, else "". */
function loadMachineId(): string {
  if (machineIdCache) return machineIdCache;
  if (!isInContainer()) {
    for (const candidate of MACHINE_ID_FILES) {
      try {
        const value = readFileSync(candidate, "utf8").trim();
        if (isUsableMachineId(value)) return (machineIdCache = value);
      } catch {}
    }
  }
  if (process.platform === "darwin") {
    const ran = spawnSync("/usr/sbin/ioreg", ["-rd1", "-c", "IOPlatformExpertDevice"], { encoding: "utf8", timeout: 2000 });
    const found = ran.status === 0 ? (/"IOPlatformUUID"\s*=\s*"([0-9A-Fa-f-]+)"/.exec(ran.stdout ?? "") ?? [])[1] : undefined;
    const value = found ? found.replace(/-/g, "").toLowerCase() : "";
    if (isUsableMachineId(value)) return (machineIdCache = value);
  }
  return "";
}

/** `probe.foundation.identity.environment.read_environment(...).is_container`, from this process's environment. */
function isInContainer(): boolean {
  if (process.env.KUBERNETES_SERVICE_HOST) return true;
  if (isContainerCache === null) {
    const read = (file: string): string => {
      try {
        return readFileSync(file, "utf8");
      } catch {
        return "";
      }
    };
    const cgroups = `${read("/proc/self/cgroup")}\n${read("/proc/1/cgroup")}`;
    isContainerCache = existsSync("/run/.containerenv") || existsSync("/.dockerenv")
      || CGROUP_WORDS.some((word) => cgroups.includes(word));
  }
  return isContainerCache || Boolean((process.env.container ?? "").trim());
}

/** The file as an object, or {}: no symlink, regular files only, bounded (a shared home is untrusted). One
 * descriptor is checked and read, as the tap's `_read` does, so a file swapped in between can never block pi. */
function readDeviceFile(path: string): Record<string, unknown> {
  let fd: number | null = null;
  try {
    fd = openSync(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
    if (!fstatSync(fd).isFile()) return {};
    const buffer = Buffer.alloc(MAX_DEVICE_FILE_BYTES);
    const read = readSync(fd, buffer, 0, MAX_DEVICE_FILE_BYTES, 0);
    const data: unknown = JSON.parse(buffer.subarray(0, read).toString("utf8"));
    return typeof data === "object" && data !== null && !Array.isArray(data) ? (data as Record<string, unknown>) : {};
  } catch {
    return {};
  } finally {
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {}
    }
  }
}
