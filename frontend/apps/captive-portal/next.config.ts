import type { NextConfig } from "next";

const basePath = process.env.WIFLOW_BASE_PATH?.trim() || undefined;
const allowedDevOrigins = (process.env.WIFLOW_ALLOWED_DEV_ORIGINS || "")
  .split(",")
  .map((origin) => origin.trim())
  .filter(Boolean);

const nextConfig: NextConfig = {
  transpilePackages: ["@wiflow/types"],
  ...(basePath ? { basePath } : {}),
  ...(allowedDevOrigins.length > 0 ? { allowedDevOrigins } : {}),
};

export default nextConfig;
