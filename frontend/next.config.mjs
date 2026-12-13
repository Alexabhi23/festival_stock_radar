/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The backend lives on Render. Anything the browser calls must be allowed
  // through CORS on the backend side (see backend/main.py).
  env: {},
};

export default nextConfig;
