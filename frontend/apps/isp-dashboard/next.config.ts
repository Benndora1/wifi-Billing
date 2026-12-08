import type { NextConfig } from "next";

const basePath = process.env.WIFLOW_BASE_PATH?.trim() || undefined;

const nextConfig: NextConfig = {
  transpilePackages: ["@wiflow/types"],
  ...(basePath ? { basePath } : {}),
};

export default nextConfig;
