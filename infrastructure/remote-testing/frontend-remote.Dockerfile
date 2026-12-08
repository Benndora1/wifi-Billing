FROM node:22-alpine

WORKDIR /app

COPY package.json turbo.json ./
COPY apps/isp-dashboard/package.json ./apps/isp-dashboard/package.json
COPY apps/captive-portal/package.json ./apps/captive-portal/package.json
COPY apps/marketing/package.json ./apps/marketing/package.json
COPY packages/types/package.json ./packages/types/package.json

RUN npm install

COPY . .

EXPOSE 3000 3001 3002

CMD ["npm", "run", "dev", "--workspace=@wiflow/isp-dashboard"]
