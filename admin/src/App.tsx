import { RouterProvider } from 'react-router-dom';
import { router } from './router';

/** The admin site app: the router with every page (routes in router.tsx). */
export default function App() {
  return <RouterProvider router={router} />;
}