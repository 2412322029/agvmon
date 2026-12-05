<script setup>
import { useNotification } from 'naive-ui';
import { connectGossipWs } from '../composables/gossipNotif';

const notif = useNotification();

const nativeNotify =
  window.AndroidShell && typeof window.AndroidShell.notify === 'function'
    ? window.AndroidShell.notify.bind(window.AndroidShell)
    : null;

const isLocal = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';
if (!nativeNotify && isLocal && 'Notification' in window && Notification.permission === 'default') {
  Notification.requestPermission();
}

// 安卓壳里还没选服务器时不建立广播 WebSocket（选中后 openApp 会重新加载页面）
const hasServer =
  !window.AndroidShell ||
  typeof window.AndroidShell.getServer !== 'function' ||
  !!window.AndroidShell.getServer();

if (hasServer) {
  connectGossipWs((data) => {
    if (nativeNotify) {
      nativeNotify(`广播: ${data.sender}`, data.message);
      return;
    }
    notif.info({
      title: `广播: ${data.sender}`,
      content: data.message,
      duration: 5000,
    });
    if (isLocal && 'Notification' in window && Notification.permission === 'granted') {
      new Notification(`[Gossip] ${data.sender}`, {
        body: data.message,
        icon: '/favicon.ico',
      });
    }
  });
}
</script>

<template>
  <div style="display: none;" />
</template>