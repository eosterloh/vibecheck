import { lookup } from "dns/promises";
import { isIP } from "net";

export class SsrfError extends Error {}

const METADATA = new Set(["169.254.169.254", "metadata.google.internal", "metadata.internal"]);

function isPrivate(ip: string): boolean {
  if (ip === "::1" || ip.startsWith("127.") || ip.startsWith("10.") || ip.startsWith("192.168.")) return true;
  if (ip.startsWith("169.254.") || ip.toLowerCase().startsWith("fe80:")) return true;
  if (ip.startsWith("172.")) {
    const second = Number(ip.split(".")[1]);
    return second >= 16 && second <= 31;
  }
  return false;
}

export async function checkOutbound(url: string, allowPrivate: boolean): Promise<void> {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new SsrfError("URL is not valid");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new SsrfError(`refusing scheme ${parsed.protocol}`);
  }
  const host = parsed.hostname.replace(/^\[|\]$/g, "");
  if (METADATA.has(host.toLowerCase())) throw new SsrfError(`refusing metadata host ${host}`);
  const addresses = isIP(host) ? [host] : (await lookup(host, { all: true })).map((item) => item.address);
  for (const address of addresses) {
    if (address === "169.254.169.254" || address.startsWith("169.254.")) {
      throw new SsrfError(`${address} is a metadata address`);
    }
    if (isPrivate(address) && !allowPrivate) {
      throw new SsrfError(`${address} is a private address`);
    }
  }
}
