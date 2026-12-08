FROM node:22-alpine

WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3000

COPY package*.json ./
RUN npm install --omit=dev

COPY api ./api
COPY server.js ./server.js

EXPOSE 3000

USER node

CMD ["node", "server.js"]
