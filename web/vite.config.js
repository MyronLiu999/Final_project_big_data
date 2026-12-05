import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The app only uses relative /api/... URLs. In dev and preview, Vite forwards them to the
// FastAPI server (api/main.py), which reads the HBase views on the cluster.
const API = process.env.QE_API_URL ?? 'http://127.0.0.1:8000';
const proxy = { '/api': API, '/health': API };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy },
  preview: { port: 4173, proxy },
});
