import { NextResponse } from "next/server";

import { exchangeCode } from "@/lib/oauth";

export async function GET(request: Request) {
  if (!process.env.GITHUB_CLIENT_ID || !process.env.GITHUB_CLIENT_SECRET) {
    return NextResponse.json({ error: "GitHub OAuth is not configured. See SETUP.md." }, { status: 503 });
  }
  const code = new URL(request.url).searchParams.get("code");
  if (!code) {
    return NextResponse.json({ error: "GitHub did not return a code." }, { status: 400 });
  }
  try {
    const session = await exchangeCode(code);
    const origin = process.env.APP_ORIGIN ?? new URL(request.url).origin;
    const response = NextResponse.redirect(new URL("/app", origin));
    response.cookies.set("eval_login", session.login, { httpOnly: true, sameSite: "lax", path: "/" });
    return response;
  } catch {
    return NextResponse.json({ error: "GitHub sign-in failed." }, { status: 502 });
  }
}
