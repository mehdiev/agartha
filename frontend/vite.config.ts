import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"

const proxy = { "/api": "http://127.0.0.1:8000", "/docs": "http://127.0.0.1:8000", "/openapi.json": "http://127.0.0.1:8000" }

export default defineConfig({ plugins: [react()], server: { proxy }, preview: { proxy } })
