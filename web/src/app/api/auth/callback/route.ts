import { NextResponse } from "next/server";

export async function GET() {
  if (!process.env.GITHUB_CLIENT_ID || !process.env.GITHUB_CLIENT_SECRET) {
    return NextResponse.json(
      { error: "GitHub OAuth is not configured. See SETUP.md." },
      { status: 503 },
    );
  }
  return NextResponse.json(
    { error: "Token exchange is wired once the OAuth client secret is present. This response does not store a code." },
    { status: 501 },
  );
}
