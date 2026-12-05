import ComparePage from './pages/ComparePage.jsx';
import DayPage from './pages/DayPage.jsx';
import LivePage from './pages/LivePage.jsx';
import StrategyPage from './pages/StrategyPage.jsx';
import { TopNav, useHashRoute } from './ui.jsx';

const PAGES = { strategy: StrategyPage, compare: ComparePage, day: DayPage, live: LivePage };

export default function App() {
  const { page, params } = useHashRoute();
  const Page = PAGES[page] ?? StrategyPage;
  // Keyed by page so each page starts from its own URL parameters when you switch to it.
  return (
    <div className="page">
      <TopNav current={PAGES[page] ? page : 'strategy'} />
      <main className="card">
        <Page key={page} params={params} />
      </main>
      <footer className="credit">
        Research and backtesting only — no orders are sent. Results are historical, after the stated costs, and not a
        promise of future returns.
      </footer>
    </div>
  );
}
