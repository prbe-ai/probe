/**
 * Which key in a shared Probe config is this computer's (F1 D22): a port of the reader rule in
 * `agent/src/probe/foundation/machine_slot/machine_slot.py`. A home folder can be shared by many computers (cluster
 * nodes, containers mounting `~/.config`), and the server takes a machine key only from its own computer, so each
 * keeps its key in `contexts.<ctx>.machines.<its machine id>`. `agent/tests/test_machine_slot_parity.py` runs this
 * and the Python rule on one fixture table.
 */

import { getTokenFingerprint, MACHINE_TOKEN_KIND, TOKEN_KIND_KEY, TOKEN_SHA256_KEY } from "./machineKey.js";

/** Context key: `{<device_instance_id>: {<SLOT_FIELDS>}}`, one key slot per computer on a shared home. */
export const MACHINES_KEY = "machines";
/** Context key: the computer the top-level `token` belongs to (absent: not yet known). */
export const TOKEN_DEVICE_KEY = "token_device";
export const TOKEN_KEY = "token";
/** What a slot holds: the key and the records tied to that one key. Everything else in a context is shared. */
export const SLOT_FIELDS = [
  TOKEN_KEY,
  "token_kind",
  "token_sha256",
  "machine_key_daemon",
  "machine_key_refused",
  "machine_key_done",
  "machine_key_restart",
  "identity",
] as const;

/** Where this computer's key sits in one context. */
export const KeyPlace = {
  Slot: "slot",
  TopLevel: "top_level",
  None: "none",
} as const;
export type KeyPlaceValue = (typeof KeyPlace)[keyof typeof KeyPlace];

type Context = Record<string, unknown>;

const isObject = (value: unknown): value is Context =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function hasToken(context: Context): boolean {
  const token = context[TOKEN_KEY];
  return typeof token === "string" && token.trim().length > 0;
}

/** Is the context's top-level `token` marked as a machine key (its kind and its own fingerprint)? */
export function isMachineMarked(context: Context): boolean {
  if (!hasToken(context)) return false;
  const token = (context[TOKEN_KEY] as string).trim();
  return context[TOKEN_KIND_KEY] === MACHINE_TOKEN_KIND && context[TOKEN_SHA256_KEY] === getTokenFingerprint(token);
}

/** This computer's slot when it holds a key, else null. */
export function getSlot(context: Context, deviceId: string | null): Context | null {
  const machines = context[MACHINES_KEY];
  if (!deviceId || !isObject(machines) || !Object.prototype.hasOwnProperty.call(machines, deviceId)) return null;
  const slot = machines[deviceId];
  return isObject(slot) && hasToken(slot) ? { ...slot } : null;
}

/** The reader rule: this id's slot; else the top-level key when it is not machine-marked (a legacy `api` key,
 * shared), or its `token_device` is absent or this id; else none (this computer is not signed in). */
export function findKeyPlace(context: Context, deviceId: string | null): KeyPlaceValue {
  if (getSlot(context, deviceId) !== null) return KeyPlace.Slot;
  if (!hasToken(context)) return KeyPlace.None;
  const owner = context[TOKEN_DEVICE_KEY];
  if (!isMachineMarked(context) || !owner || owner === deviceId) return KeyPlace.TopLevel;
  return KeyPlace.None;
}

/** The context as this computer reads it: its own key and that key's records (`SLOT_FIELDS`), the shared rest.
 * No other computer's slot is in it. */
export function pickMachineCredentials(context: Context, deviceId: string | null): Context {
  const shared: Context = { ...context };
  delete shared[MACHINES_KEY];
  const place = findKeyPlace(context, deviceId);
  if (place === KeyPlace.TopLevel) return shared;
  for (const field of SLOT_FIELDS) delete shared[field];
  if (place === KeyPlace.Slot) {
    // Only the slot's own fields: a stray `base_url` in a slot never redirects a key.
    const slot = getSlot(context, deviceId) ?? {};
    for (const field of SLOT_FIELDS) if (field in slot) shared[field] = slot[field];
  }
  return shared;
}

/** Does the context hold a key this computer does not read (another computer's slot or top-level key)? */
export function hasOtherMachineKey(context: Context, deviceId: string | null): boolean {
  const machines = context[MACHINES_KEY];
  if (isObject(machines)
    && Object.entries(machines).some(([name, slot]) => name !== deviceId && isObject(slot) && hasToken(slot))) {
    return true;
  }
  return hasToken(context) && findKeyPlace(context, deviceId) !== KeyPlace.TopLevel;
}

/** Does the context say which computer a key belongs to (slots, or a known top-level owner)? Without either, every
 * computer reads the context as it is and no machine id need be read. */
export function hasMachineSlots(context: Context): boolean {
  return MACHINES_KEY in context || TOKEN_DEVICE_KEY in context;
}
