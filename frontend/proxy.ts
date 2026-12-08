/**
 * Runs before a page renders: no session cookie -> straight to /login, without
 * flashing the app first. The backend still checks the session on EVERY API call;
 * this is only a fast UX redirect, not the security boundary.
 */
import { NextResponse, type NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  const loggedIn = request.cookies.has("t2s_session");
  const onLogin = request.nextUrl.pathname === "/login";
  if (!loggedIn && !onLogin) {
    const url = new URL("/login", request.url);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // Pages only: not the API proxy, Next.js assets or the favicon.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
};
