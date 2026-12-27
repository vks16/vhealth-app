import { createBrowserRouter } from 'react-router-dom';
import { RootLayout } from './components/layout/RootLayout';
import { LoginPage } from './pages/auth/LoginPage';
import { SignupPage } from './pages/auth/SignupPage';
import { OrgOverviewPage } from './pages/org/OrgOverviewPage';
import { OrgDetailPage } from './pages/org/OrgDetailPage';
import { AppsPage } from './pages/apps/AppsPage';
import { UsagePage } from './pages/usage/UsagePage';
import { BillingPage } from './pages/billing/BillingPage';
import { OrderPage } from './pages/billing/OrderPage';
import { SettingsPage } from './pages/settings/SettingsPage';
import { SupportPage } from './pages/support/SupportPage';
import { SupportTicketPage } from './pages/support/SupportTicketPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { InvitePage } from './pages/auth/InvitePage';

export const router = createBrowserRouter([
  {
    path: '/',
    element: <RootLayout />,
    children: [
      { index: true, element: <OrgOverviewPage /> },
      { path: 'login', element: <LoginPage /> },
      { path: 'signup', element: <SignupPage /> },
      { path: 'invite', element: <InvitePage /> },
      { path: 'orgs', element: <OrgOverviewPage /> },
      { path: 'orgs/:orgId', element: <OrgDetailPage /> },
      { path: 'apps', element: <AppsPage /> },
      { path: 'usage', element: <UsagePage /> },
      { path: 'billing', element: <BillingPage /> },
      { path: 'billing/orders/:orderId', element: <OrderPage /> },
      { path: 'settings', element: <SettingsPage /> },
      { path: 'support', element: <SupportPage /> },
      { path: 'support/:ticketId', element: <SupportTicketPage /> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]);