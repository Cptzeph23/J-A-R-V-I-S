import type { ApiClient } from "./api/client";
import { AuthProvider } from "./auth/AuthProvider";
import { AppRoutes } from "./routes";

export function App({ client }: { client: ApiClient }) {
  return (
    <AuthProvider client={client}>
      <AppRoutes />
    </AuthProvider>
  );
}
