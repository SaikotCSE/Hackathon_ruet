import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { Banks } from "./pages/admin/Banks";
import { Overview } from "./pages/admin/Overview";
import { Blocked } from "./pages/Blocked";
import { CasePage } from "./pages/CasePage";
import { Cases } from "./pages/Cases";
import { Corrections } from "./pages/Corrections";
import { Documents } from "./pages/Documents";
import { Freezes } from "./pages/Freezes";
import { Messages } from "./pages/Messages";
import { Notices } from "./pages/Notices";
import { SignIn } from "./pages/SignIn";
import { SignUp } from "./pages/SignUp";
import { RunProvider } from "./run";
import { useSession } from "./session";

/** The pages only hide what someone can't use. The server decides what each person may read. */
export function App() {
  const { viewer } = useSession();
  if (!viewer) {
    return (
      <Routes>
        <Route path="/sign-up" element={<SignUp />} />
        <Route path="*" element={<SignIn />} />
      </Routes>
    );
  }
  if (viewer.blocked) return <Blocked viewer={viewer} reason={viewer.blocked} />;
  const isAdmin = viewer.role === "admin";
  return (
    <RunProvider>
      <Shell viewer={viewer}>
        <Routes>
          <Route path="/cases" element={<Cases />} />
          <Route path="/cases/:id" element={<CasePage />} />
          <Route path="/freezes" element={<Freezes />} />
          <Route path="/messages" element={<Messages />} />
          {isAdmin ? (
            <>
              <Route path="/overview" element={<Overview />} />
              <Route path="/banks" element={<Banks />} />
            </>
          ) : (
            <>
              <Route path="/notices" element={<Notices />} />
              <Route path="/documents" element={<Documents />} />
              <Route path="/corrections" element={<Corrections />} />
            </>
          )}
          <Route path="*" element={<Navigate to={isAdmin ? "/overview" : "/cases"} replace />} />
        </Routes>
      </Shell>
    </RunProvider>
  );
}
