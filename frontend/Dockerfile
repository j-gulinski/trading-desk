FROM node:20.20.2-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

FROM nginx:1.31.11-alpine

COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html

# The image's default site would be written to by its entrypoint scripts, which a non-root user cannot do.
RUN rm /etc/nginx/conf.d/default.conf

USER nginx
EXPOSE 8080
# SIGTERM is nginx's fast shutdown: open event streams close at once instead of holding the stop.
STOPSIGNAL SIGTERM
