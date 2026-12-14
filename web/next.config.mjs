// 后端地址可用 API_ORIGIN 覆盖，默认本机 8000
const apiOrigin = process.env.API_ORIGIN || 'http://127.0.0.1:8000';

const nextConfig = {
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: apiOrigin + '/api/:path*',
      },
    ];
  },
};

export default nextConfig;
