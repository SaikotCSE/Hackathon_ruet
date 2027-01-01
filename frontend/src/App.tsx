import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { Blocked } from "./pages/Blocked";
import { Notices } from "./pages/Notices";
import { SignIn } from "./pages/SignIn";
import { SignUp } from "./pages/SignUp";
import { useSession } from "./session";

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
  return (
    <Shell viewer={viewer}>
      <Routes>
        {viewer.role === "officer" && <Route path="/notices" element={<Notices />} />}
        <Route path="*" element={<Navigate to="/notices" replace />} />
      </Routes>
    </Shell>
  );
}
