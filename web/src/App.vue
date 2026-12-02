<script setup>
import {
  ApiOutlined,
  ApartmentOutlined,
  CodeOutlined,
  ControlFilled,
  ExceptionOutlined,
  FileTextOutlined,
  FunctionOutlined,
  HomeOutlined,
  InfoCircleOutlined,
  LinkOutlined,
  LoginOutlined,
  MenuOutlined,
  MessageOutlined,
  QrcodeOutlined,
  RadiusSettingOutlined,
  RobotOutlined,
  SettingOutlined,
  SwitcherOutlined,
  SwapOutlined,
  ToolOutlined,
  WifiOutlined,
} from '@vicons/antd';
import { FileUpload, MapMarkedAlt, Server, Tasks } from "@vicons/fa";
import {
  darkTheme,
  dateZhCN,
  lightTheme,
  NButton,
  NConfigProvider,
  NDialogProvider,
  NDropdown,
  NGlobalStyle,
  NIcon,
  NMenu,
  NMessageProvider,
  NNotificationProvider,
  zhCN
} from 'naive-ui';
import { computed, h, onMounted, onUnmounted, provide, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import GossipNotifToast from './components/GossipNotifToast.vue';
import ShellPanel from './components/ShellPanel.vue';
import { applyBodyBg } from './composables/bg';
import { useAccentColor } from './composables/theme';
import { sendPagePath } from './composables/gossipNotif';
import { ribbon } from './composables/ribbon';
import { useScrollCat } from './composables/scrollCat';
import { useShellStore } from './composables/useShellStore';

const shellStore = useShellStore();
shellStore.checkEnabled();

const { showScrollCat } = useScrollCat();

// 快速终端抽屉 ref
const shellPanelRef = ref(null);

// Ctrl+` 切换快速终端
function onGlobalKeydown(e) {
  if (e.ctrlKey && e.key === '`') {
    e.preventDefault();
    shellPanelRef.value?.toggle();
  }
}
onMounted(() => document.addEventListener('keydown', onGlobalKeydown));
onUnmounted(() => document.removeEventListener('keydown', onGlobalKeydown));
const buildTime = __BUILD_TIME__ || "null";
const REPO = 'https://github.com/2412322029/agvmon';
const backendVersion = ref("");
const backendGitHash = ref("");
const router = useRouter();
const route = useRoute();
const clicktimes = ref(Number(localStorage.getItem('clicktimes')) || 3);
const darkMode = ref(localStorage.getItem('dark_mode') === 'true');

async function fetchBackendVersion() {
  try {
    const resp = await fetch("/api/util/version");
    const data = await resp.json();
    backendVersion.value = data.version || "";
    backendGitHash.value = data.git_hash || "";
  } catch {}
}
fetchBackendVersion();

function scrollToTop(e) {
  e?.preventDefault?.();
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
}

onMounted(() => {
  applyBodyBg();
  document.documentElement.dataset.theme = darkMode.value ? 'dark' : 'light';
  if (clicktimes.value > 0) {
    ribbon(clicktimes.value);
  }

  const backToTop = document.querySelector('.back-to-top');
  const handleScroll = () => {
    const scroHei = window.scrollY || document.documentElement.scrollTop;
    if (scroHei > 500) {
      backToTop.style.top = '-200px';
    } else {
      backToTop.style.top = '-999px';
    }
  };
  window.addEventListener('scroll', handleScroll);
  backToTop.addEventListener('click', scrollToTop);

  onUnmounted(() => {
    window.removeEventListener('scroll', handleScroll);
    backToTop.removeEventListener('click', scrollToTop);
  });
});

watch(darkMode, (newVal) => {
  document.documentElement.dataset.theme = newVal ? 'dark' : 'light';
});

watch(route, (newRoute) => {
  const title = newRoute.meta.disc || 'AGV监控系统';
  document.title = title;
  sendPagePath(newRoute.path);
}, { immediate: true });

provide('darkMode', darkMode);

const theme = computed(() => darkMode.value ? darkTheme : lightTheme);

const { accentColor, themeOverrides, loadFromServer } = useAccentColor()
loadFromServer()

// Helper function to render icons
const renderIcon = (icon) => {
  return () => h(NIcon, null, { default: () => h(icon) });
};

// Menu structure for desktop with submenus and icons
const menuOptions = computed(() => [
  {
    label: '首页',
    key: '/',
    icon: renderIcon(HomeOutlined),
    onClick: () => router.push('/')
  },
  {
    label: 'AI 助手',
    key: '/assistant',
    icon: renderIcon(RobotOutlined),
    onClick: () => router.push('/assistant')
  },
  {
    label: '管理',
    key: 'system',
    icon: renderIcon(ApiOutlined),
    children: [
      {
        label: '服务管理',
        key: '/service',
        icon: renderIcon(Server),
        onClick: () => router.push('/service')
      },
      {
        label: 'SSH 连接',
        key: '/ssh',
        icon: renderIcon(LinkOutlined),
        onClick: () => router.push('/ssh')
      },
      {
        label: 'SSH 连接管理',
        key: '/ssh-mgr',
        icon: renderIcon(RadiusSettingOutlined),
        onClick: () => router.push('/ssh-mgr')
      },
      {
        label: 'TCP 客户端',
        key: '/tcp-client',
        icon: renderIcon(SwapOutlined),
        onClick: () => router.push('/tcp-client')
      },
      {
        label: '用户脚本',
        key: '/user-script',
        icon: renderIcon(FunctionOutlined),
        onClick: () => router.push('/user-script')
      },
      {
        label: 'Lua 帮助',
        key: '/lua-help',
        icon: renderIcon(FileTextOutlined),
        onClick: () => router.push('/lua-help')
      }
    ]
  },
  {
    label: '工具',
    key: 'tools',
    icon: renderIcon(ToolOutlined),
    children: [
      {
        label: '异常记录',
        key: '/exception-records',
        icon: renderIcon(ExceptionOutlined),
        onClick: () => router.push('/exception-records')
      },
      {
        label: '日志分析',
        key: '/log-parser',
        icon: renderIcon(FileTextOutlined),
        onClick: () => router.push('/log-parser')
      },
      {
        label: 'AGV-EQ协议解析',
        key: '/agv-eq-protocol-parser',
        icon: renderIcon(SwitcherOutlined),
        onClick: () => router.push('/agv-eq-protocol-parser')
      },
      {
        label: '电梯报文工具',
        key: '/lift-protocol',
        icon: renderIcon(ApartmentOutlined),
        onClick: () => router.push('/lift-protocol')
      },
      {
        label: '文件上传管理',
        key: '/file-upload',
        icon: renderIcon(FileUpload),
        onClick: () => router.push('/file-upload')
      },
      {
        label: '聊天室',
        key: '/chat',
        icon: renderIcon(MessageOutlined),
        onClick: () => router.push('/chat')
      },
      {
        label: 'DM编解码',
        key: '/dmdtx-decode',
        icon: renderIcon(QrcodeOutlined),
        onClick: () => router.push('/dmdtx-decode')
      },
      ...(shellStore.enabled.value ? [{
        label: 'Web Shell',
        key: '/shell',
        icon: renderIcon(CodeOutlined),
        onClick: () => { router.push('/shell'); }
      }] : []),
      {
        label: '局域网',
        key: '/gossip',
        icon: renderIcon(WifiOutlined),
        onClick: () => router.push('/gossip')
      }
    ]
  },
  {
    label: '外部服务',
    key: 'external',
    icon: renderIcon(LinkOutlined),
    children: [
      {
        label: 'RCS Web 登录',
        key: '/rcs-web-login',
        icon: renderIcon(LoginOutlined),
        onClick: () => router.push('/rcs-web-login')
      },
      {
        label: '任务查询',
        key: '/task-query',
        icon: renderIcon(Tasks),
        onClick: () => router.push('/task-query')
      },
      {
        label: '任务派发',
        key: '/task-dispatch',
        icon: renderIcon(Tasks),
        onClick: () => router.push('/task-dispatch')
      },
      {
        label: 'TOP 地图属性',
        key: '/map',
        icon: renderIcon(MapMarkedAlt),
        onClick: () => router.push('/map')
      },
      {
        label: '地图监控',
        key: '/topology',
        icon: renderIcon(ApartmentOutlined),
        onClick: () => router.push('/topology')
      },
      {
        label: 'WCS设备状态',
        key: '/wcs-status',
        icon: renderIcon(ControlFilled),
        onClick: () => router.push('/wcs-status')
      }
    ]
  },
  {
    label: "设置",
    key: "/setting",
    icon: renderIcon(SettingOutlined),
    onClick: () => router.push('/setting')
  },
  {
    label: "关于",
    key: "/about",
    icon: renderIcon(InfoCircleOutlined),
    onClick: () => router.push('/about')
  }
]);

// Mobile menu options without icons to simplify mobile view
const mobileMenuOptions = computed(() =>
  JSON.parse(JSON.stringify(menuOptions.value)).map(item => {
  const newItem = { ...item };
  // Remove icons from mobile menu for cleaner appearance
  delete newItem.icon;
  if (newItem.children) {
    newItem.children = newItem.children.map(child => {
      const newChild = { ...child };
      delete newChild.icon;
      return newChild;
    });
  }
  return newItem;
}));

// 处理移动端菜单选择
const handleMobileMenuSelect = (key) => {
  // 检查是否是路由路径（以/开头），否则不做任何操作
  if (key.startsWith('/')) {
    router.push(key);
  }
};
// 处理菜单选择事件
const handleUpdateValue = (key) => {
  if (key.startsWith('/')) {
    router.push(key);
  }
};
// 检测是否为移动端
const isMobile = ref(false);

// 当前路由路径，用于高亮当前页面
const currentRoute = computed(() => route.path);

// 更新窗口大小检测函数
const updateIsMobile = () => {
  isMobile.value = window.innerWidth < 992;
};

// 组件挂载时初始化
onMounted(() => {
  updateIsMobile();
  window.addEventListener('resize', updateIsMobile);
});

// 组件卸载时移除事件监听器
onUnmounted(() => {
  window.removeEventListener('resize', updateIsMobile);
});
</script>

<template>

  <n-config-provider :locale="zhCN" :date-locale="dateZhCN" :theme="theme" :theme-overrides="themeOverrides">
    <n-notification-provider>
    <n-message-provider>
      <n-dialog-provider>
        <GossipNotifToast />
        <!-- 顶部导航 -->
        <div class="top-nav">
          <!-- 桌面端显示完整菜单 -->
          <div v-if="!isMobile" class="desktop-menu">
            <NMenu mode="horizontal" :options="menuOptions" :value="currentRoute" @update:value="handleUpdateValue"
              style="height: 60px; line-height: 60px;align-items: center;" responsive :indent="18" />
          </div>
          <!-- 移动端显示汉堡菜单 -->
          <div v-else class="mobile-menu">
            <NDropdown trigger="click" :options="mobileMenuOptions" placement="bottom-start"
              @select="handleMobileMenuSelect" :keyboard="true" :show-arrow="true">
              <NButton quaternary circle>
                <NIcon :component="MenuOutlined" />
              </NButton>
            </NDropdown>
          </div>
        </div>

        <!-- 主要内容区域 -->
        <main id="main-content">
          <router-view />
          <div v-show="showScrollCat" class="back-to-top cd-top faa-float animated cd-is-visible" style="top: -900px;"></div>
          <footer
            class="app-footer"
            :class="{ 'footer-hidden-chat': route.path === '/chat' || route.path === '/assistant' }"
            :style="{ '--accent': accentColor || '#18a058' }"
          >
            <div class="footer-inner">
              <div class="footer-brand">
                <span class="footer-mark"><NIcon :component="RobotOutlined" /></span>
                <span class="footer-name">AGVmon</span>
                <span class="footer-sep">·</span>
                <span>© 2026 Lolik</span>
                <span
                  v-if="backendVersion"
                  class="footer-ver"
                  :title="'build: ' + buildTime + (backendGitHash ? ' · ' + backendGitHash : '')"
                >v{{ backendVersion }}</span>
              </div>
              <div class="footer-links">
                <a :href="REPO" target="_blank" rel="noopener">GitHub</a>
                <span>·</span>
                <a href="/docs" target="_blank" rel="noopener">Swagger</a>
                <span>·</span>
                <a href="/redoc" target="_blank" rel="noopener">ReDoc</a>
                <span>·</span>
                <a href="#" @click.prevent="scrollToTop">回到顶部 ↑</a>
              </div>
            </div>
          </footer>
          <canvas id="cbg" class="rib"
            style="opacity: 0.6; position: fixed; top: 0px; left: 0px; z-index: -2; width: 100%; height: 70%; pointer-events: none;">
          </canvas>
        </main>

        <!-- 全局终端面板 — 所有页面共享 -->
        <ShellPanel ref="shellPanelRef" v-if="shellStore.enabled.value" />
      </n-dialog-provider>
    </n-message-provider>
    </n-notification-provider>
    <n-global-style />
  </n-config-provider>
</template>

<style scoped>
/* 全局样式 */
a {
  color: #1890ff;
  text-decoration: none;
  transition: color 0.2s ease;
}
#main-content {
  padding: 3px;
  max-width: 1400px;
  margin: 0 auto;
}

/* ── 全站页脚 ── */
.app-footer {
  margin-top: 40px;
  font-size: 11.5px;
  color: rgb(118, 124, 130);
  /* 与关于页一致的柔光，保证页脚在动态丝带上也清晰 */
  text-shadow: 0 1px 2px #fff, 0 0 12px #fff, 0 0 24px #fff;
}

[data-theme="dark"] .app-footer {
  color: rgba(255, 255, 255, 0.52);
  text-shadow: 0 1px 2px #18181c, 0 0 12px #18181c, 0 0 24px #18181c;
}

/* 聊天室保持全屏，仅隐藏页脚，不参与路由容器重排 */
.app-footer.footer-hidden-chat {
  display: none;
}

.footer-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  max-width: 960px;
  margin: 0 auto;
  padding: 20px 16px 6px;
  border-top: 1px solid #ebebf0;
}

[data-theme="dark"] .footer-inner {
  border-top-color: rgba(255, 255, 255, 0.12);
}

.footer-brand {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  font-weight: 600;
  color: rgb(51, 54, 57);
}

[data-theme="dark"] .footer-brand {
  color: rgba(255, 255, 255, 0.82);
}

.footer-mark {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  font-size: 11px;
  color: #fff;
  background: var(--accent, #18a058);
}

.footer-name {
  font-weight: 650;
}

.footer-sep {
  color: #d9d9d9;
}

[data-theme="dark"] .footer-sep {
  color: rgba(255, 255, 255, 0.18);
}

.footer-ver {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  font-weight: 400;
  color: rgb(150, 155, 160);
}

[data-theme="dark"] .footer-ver {
  color: rgba(255, 255, 255, 0.42);
}

.footer-links {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
}

.footer-links span {
  color: #d9d9d9;
}

[data-theme="dark"] .footer-links span {
  color: rgba(255, 255, 255, 0.18);
}

.footer-links a {
  color: inherit;
  text-decoration: none;
  transition: color 0.16s ease;
}

.footer-links a:hover {
  color: var(--accent, #18a058);
}

@media (max-width: 640px) {
  .footer-inner {
    align-items: flex-start;
    flex-direction: column;
    gap: 9px;
    padding: 18px 12px 6px;
  }
}

@media (max-width: 992px) {
  #main-content {
    margin-top: 30px;
  }
}

@media (min-width: 992px) {
  #main-content {
    margin-top: 60px;
  }
}

.top-nav {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 1000;
  backdrop-filter: blur(20px) saturate(1.3);
}

[data-theme="dark"] .top-nav {
  border-bottom: 1px solid #656565;
  background-color: rgba(20, 20, 20, 0.6);
}

[data-theme="light"] .top-nav {
  border-bottom: 1px solid #292929;
  background-color: rgba(255, 255, 255, 0.6);
}

:deep(.n-menu) {
  background-color: transparent;
  border-bottom: none;
  transition: all 0.3s ease;
}

:deep(.n-menu-item) {
  font-size: 16px;
  font-weight: 500;
  transition: all 0.2s ease;
  border-radius: 6px;
  margin: 0 4px;
}

:deep(.n-menu-item:hover) {
  background-color: rgba(0, 0, 0, 0.05);
}

:deep(.n-submenu .n-submenu-arrow) {
  transition: transform 0.2s ease;
}

/* Active/current route styling */
/* :deep(.n-menu-item--selected) {
  background-color: rgba(0, 100, 255, 0.1) !important;
  color: #1890ff;
  font-weight: 600;
} */

/* 移动端适配 */
@media (max-width: 992px) {
  :deep(.n-menu) {
    font-size: 14px;
  }

  :deep(.n-menu-item) {
    font-size: 13px;
    /* Slightly larger font for better touch targets */
    padding: 0 8px !important;
    /* Better touch target size */
  }

  :deep(.n-menu-item-content) {
    min-height: 44px;
    display: flex;
    align-items: center;
  }

  /* 针对小屏幕设备 */
  @media (max-width: 576px) {
    :deep(.n-menu-item) {
      font-size: 12px;
      padding: 0 6px !important;
    }

    :deep(.n-menu) {
      height: 54px !important;
      line-height: 54px !important;
    }
  }
}

/* 移动端菜单样式 */
.mobile-menu {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  /* 将按钮靠右对齐 */
  height: 40px;
  padding-right: 30px;
  /* Increased padding for better spacing */
  transition: all 0.3s ease;
}

.desktop-menu {
  width: 100%;
}

/* 优化移动端下拉菜单样式 */
@media (max-width: 992px) {
  :deep(.n-dropdown-option) {
    padding: 10px 16px;
    border-radius: 4px;
    margin: 2px 8px;
    transition: all 0.2s ease;
  }

  :deep(.n-dropdown-option:hover) {
    background-color: rgba(0, 0, 0, 0.04);
  }

  :deep(.n-dropdown-option-body) {
    font-size: 15px;
    padding: 8px 16px;
  }

  :deep(.n-dropdown) {
    max-height: 70vh;
    overflow-y: auto;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
    border-radius: 8px;
  }
}

/* Smooth transitions for menu interactions */
:deep(.n-menu-item-content .n-base-icon),
:deep(.n-menu-item .n-icon) {
  transition: all 0.2s ease;
}

/* Adjust submenu styling */
:deep(.n-submenu .n-submenu-trigger) {
  border-radius: 6px;
}
</style>
