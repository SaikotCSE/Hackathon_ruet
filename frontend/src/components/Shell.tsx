import { type ReactNode, useEffect } from "react";
import { NavLink, useLocation, useNavigationType } from "react-router-dom";
import { useSession, type Viewer } from "../session";
import { Logo } from "./Welcome";

const PAGES: Record<Viewer["role"], [path: string, label: string][]> = {
  admin: [
    ["/overview", "Overview"],
    ["/cases", "Cases"],
    ["/messages", "Messages"],
    ["/freezes", "Freezes"],
    ["/banks", "Banks"],
  ],
  officer: [
    ["/cases", "Cases"],
    ["/messages", "Messages"],
    ["/freezes", "Freezes"],
    ["/notices", "Notices"],
    ["/documents", "Documents"],
    ["/corrections", "Corrections"],
  ],
};

export function Shell({ viewer, children }: { viewer: Viewer; children: ReactNode }) {
  const { signOut } = useSession();
  const { pathname, hash } = useLocation();
  const arrival = useNavigationType();
  // A new page starts at its top. Going back returns to where the reader was.
  useEffect(() => {
    if (arrival !== "POP" && !hash) window.scrollTo(0, 0);
  }, [pathname]);
  return (
    <>
      <header className="top">
        <div className="top-inner">
          <Logo />
          <span className="whose">{viewer.bank_name ?? "Administrator"}</span>
          <nav>
            {PAGES[viewer.role].map(([path, label]) => (
              <NavLink key={path} to={path}>
                {label}
              </NavLink>
            ))}
          </nav>
          <span className="who">{viewer.email}</span>
          <button className="quiet" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>
      <main className="page">{children}</main>
    </>
  );
}
