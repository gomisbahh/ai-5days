FROM node:22-alpine

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install --omit=dev && npm cache clean --force

COPY src ./src

RUN mkdir -p /app/auth_info_baileys && chown -R node:node /app && chmod 0700 /app/auth_info_baileys

USER node

CMD ["node", "--max-old-space-size=128", "src/index.js"]
