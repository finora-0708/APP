import { Routes, Route } from "react-router-dom";
import AdminLayout from "./layouts/AdminLayout";
import Overview from "./pages/Overview";
import TelegramAccount from "./pages/TelegramAccount";
import Automation from "./pages/Automation";
import Payments from "./pages/Payments";
import Plans from "./pages/Plans";
import BotSettings from "./pages/BotSettings";
import System from "./pages/System";

export default function App() {
  return (
    <Routes>
      <Route element={<AdminLayout />}>
        <Route index element={<Overview />} />
        <Route path="telegram" element={<TelegramAccount />} />
        <Route path="automation" element={<Automation />} />
        <Route path="payments" element={<Payments />} />
        <Route path="plans" element={<Plans />} />
        <Route path="bot" element={<BotSettings />} />
        <Route path="system" element={<System />} />
      </Route>
    </Routes>
  );
}
