"""The files of QIDI's touchscreen app that releases before 26.12.23.1 changed. The app doesn't run while Valve Oil is
installed, so Valve Oil leaves it as QIDI ships it, and the next install, update, or uninstall puts back what an earlier
release changed (system_optimizations.py, _restore_touchscreen_files). Only a file that is byte for byte one of these is
Valve Oil's. Anything else is QIDI's or the operator's and stays."""

from __future__ import annotations

# The operations of the ledgers and journals earlier releases wrote.
APP_OPERATION = "qidiclient_firmware_version_popup"
IMAGES_OPERATION = "qidiclient_static_gifs"
OPERATIONS = (APP_OPERATION, IMAGES_OPERATION)

APP = "/home/qidi/QIDI_Client/bin/qidiclient"
IMAGES = "/home/qidi/QIDI_Client/access"

# The SHA-256 of an empty file, which a power cut in an earlier release could leave of either.
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

# The still images put over the app's animations.
IMAGES_SHA256 = frozenset({
    "638a2a3072f86c06b44063b5b69de3a75764f3793b9b39f563fe3d29d800073d",
    "1fd8addc8f339733318ab5955f19254d1357d1543e868566474fb377a26898f8",
    "a7f247ea9600d74d03751bd9d330de0e45cd0b895f68c43c4948b1bde9f8997f",
    "0af3eb64ef16eca4bbedabed2dca3ac9b0e2a1d7a66d3b362d6df452a94de82f",
    "68f20ec613938bfb0fec3d3f16787c649f862da48f3c246b2957343ddf03c696",
    "d9e034d88be50c6d32dda8a3172c01f130963a5dce40bf0852cdbfa3fd2f4291",
    "51ed765def2707481217cccd6a33a0dec07283b979e9a52236a19ab17b3514ce",
    "2873928a190a08a97969f95b67c06ff97dea07cf26c9991ddb3645075827d878",
    "dde82b1c7972a2a097607df2c30fdd516aeabdcdfc648a7ed61df5fd16b6b6fc",
    "82141a9283a58117593d53cc68cb43d388ed78a53b49a3535aa1d0477ca5aebf",
    "b99fffab81c3263b64a6de368ae209e69049b671d9698f8ba23ee39114d596a5",
    "08b02466abf2ed49873cca1f1d6027bc3b0ad0f4c522236d4ec927dd2dbbaa9b",
    "250518db94c0e3014b1d70b67461b6467a2bbae810e79649749985ac321085cf",
    "4cb63e48f667839565d4246ec83b0f653efdcf41dad06cded45e5b742e02764d",
})
# QIDI's app has no animations here on the Plus 5 and the Smart 5, so QIDI's package left Valve Oil's images, and the
# install after it recorded them as QIDI's. Elsewhere the package put QIDI's back.
IMAGES_RECORDED_AS_QIDIS = "startup/remove/remove_img_4"

# For the SHA-256 of each app of QIDI's, every form of it that releases and development builds wrote.
PATCHED_APPS = {
    # QIDI Max 4 firmware 01.01.07.01
    "b5285d1a52f1180757360d0893f0f8ed619aaaa31d2d621917c0a963bc3fde4e": frozenset({
        "54330a53a6e048bee3c2275accfc1a00770f208122076fbfc03e415c57d1b58e",
        "ec114810c8a55693e168f100e9ae9785265c0499b3e69b6e1f37145881a7b1f8",
        "b90d2d4807f3387c7642b8094ce79b5b807b53540008fa6793cec31167c7b00d",
        "652b7dd316e6a958de11eda0e120fad1eb3f2e373cd9e5f45761cae47134bdcf",
        "4fb901e9ff3cb3e7f8a0052566214a0aabb31a9e6a6a079593aba766a934d42f",
        "4990726977597ce26d2e589e288dee24a0ac3c3048e5dc62b8df939f0a6d9c1b",
        "e111dc312b0f1b6e0b33a80058efae0abd8721fa73130b01f9838391a4e55898",
        "1985cd3e695a043eb3b6eabc45d7f800dba03339c4fb52e8dddedc4fb12eeb39",
        "12d9fb74dc73db348cd53460aa3a343f7562890408cc8c32bbe37db2e34b119a",
        "a3870f07e664f7382a22a9ee6167b5c356ed0bc836ed6e99b0f40f00c1a386c2",
        "10e74add2c9b760cd33d5b2661f145e1c1c0a37553bd9d40217a4dad3ebacd21",
        "814d22f97fd084d7c3b4342ec93c74b5b767d26b7b519421a547c3d333bac465",
        "8ffb4528a66a22b3de26ace03028dd771c234813634220fb5e17570e1540fd94",
        "c04e3d0e55a3be6107c687990e86f3b26f51b6d5b2c8e6d3b87f36cceb5cc04f",
        "2ead362a7fa4b09fd63f82db60b8d168bacc09cdbab9a73c1335a7211b88ad43",
        "f76fd32b77cdaaacf97daa8c8947862ae7d15aaf9b7df485d600a0f41ddebc08",
        "5630d1f9405de7a6599c48a6758287dd25ce8bc23c80643bc3e66654daa0058a",
        "b0e9a4a6ce399ea4feaa096851ae022d410caaa47eb2f60227c3483f46b5e138",
    }),
    # QIDI Max 4 firmware 01.01.07.02
    "9287c89267f997c8a20d3f7d2f372a4d2cb96203c2ee461e6cf90bc69741e1d7": frozenset({
        "f4f857b95a0affe9cbb3a2804b6a53b0d5da04ef44f2d53d51fbdb7dd0bc4795",
        "c725b22d9a4acfd3e074aa227d32d4edd1078f805bb3bcb8b25997324d031ea8",
        "0bdff27e75fe00492b4dcc650ba4e803b0786b9fc47179f206cde64bd33887ef",
        "2ee5b914f9be29a1a5d23a7a69c21f5429665fa72c8ac2f8874a109b23d966fa",
        "bfea6e716bed15bc6608cbafc7c2356933eb1625f1d753a9f2960864af275166",
        "089d888cea1fcb6baa9a54712aac55cdd3b5beff9cfcff4fd902aba1137e8ed6",
        "71548e2b95a402ea6ecf1ac62adefb78516eead8dd7641b8efc24b633cb8e2d8",
        "8575b6c6cfad7d1def883a14194763cdcf394e492c74004232a5ae46370d4a17",
        "82921abc9d9d3fbbb9f60be84263526ea78ae66210ea001fe4f939463a00a568",
        "849a86b7e1708d31af8d19346d247e197e2b68a9c9ab1eda8f7233e298a43a9e",
    }),
    # QIDI Plus 5 firmware 01.01.02.01
    "6c09a58a636427d468b77b78149e5305f0b1182e785a0abff67aec53b3aeb855": frozenset({
        "931435f01745e25c1afd69f485007e805dc54d152fda15fcc602eb0d3e9a5097",
        "dbaf4d41a714c16d8dbaca4a2660afe74b1658b084cac0eb547bed6de517c77d",
        "84109c22d3a8371c7e931b375e9b17cd09be9331b2c9d91af092c92456757685",
        "fa8040eabbee33def3a79dfe83f1a64ecd6d81e2194b66b8792e5d196b845849",
        "b347c19f5c150a5ce7ae95be9eefc0fe028bd6ea874f0775db214f6c5ee33b96",
        "11450f6cd76586075d1c68820e86279f2f1c53abe1599d4bcb31e03b5f798434",
        "595302f560325d63da9a79e39db52bf0d73d663c425cae18c589a9f2b81d3ed8",
        "3747eacf01bd9ac65971d01f27a265d2c4bccb14a49fec2f8297f17f120c5a87",
        "7a95c573ff94455e128fe5f6d9e8b95b55ed693cb6f27d24ca7da72a5ac97802",
        "6d39c942beca99a53ab1f3107d0e355f573f9450e3d5b66b33c83544e5b22661",
        "a269f8c78cee6bd227621cac9b1c25a28e032dbb5605d23f0e36c2731bab6aaf",
        "347265b0fd091ab6036b7a02f443e31dffece290968d551f7cca244a4ea3b021",
        "cf070af1552acc183b5ea7d3db919357e6ce689bc8f2f0eb1c5849d745ec1698",
        "950321f35419bfa9e7597c0e2a5b28e234b612a45d989b26e5bab52699aa9691",
        "e3899d3a82060e8d25aee962f119d67552a742b93b10d5bb2504febd941b1115",
        "7d836a445197a2d5cd1c4b056380f6c12868d42fd66c5ca4a4bafa3fcd618791",
        "8db64463e4a8eb24b233c6d8878e5948532a8fce8545575ed7d45423acc146ea",
        "58fe6ed91c5f609777d8b4226dae59219563b1c900d0b4ad7edfe1a2fb4a8cdc",
        "7d09badd9da98ff8bc684f96dc9084bb02a910f3e2b2f0d38a2b9f0dbfb29e12",
    }),
    # QIDI Plus 5 firmware 01.01.02.02
    "51e8f485089febd97a0ba27874710c1e95c96d367700ed15d0c6b44a960c0e2a": frozenset({
        "e699ef4b7f703a20697bea9b61fa9767c84590955f79dc1e69267411f0ed22db",
        "fc681d8eb240f6eb87d7b3059281c4399134740d9e49eb287b05d3249707da3e",
        "6826fdfe607f9e7f00da88dd8ca66d242cdf3116c7e921f28cd7de0f66fcb1e6",
        "111a72d6ec18625664bc739192d1212056fd753d8f97f5b98b5f3d6fca3ac056",
        "8df1f51426fd2190809f7a3168edc52cefceda590e20abf7fc761d620aeb0db8",
        "033363b9645bbe436edd271a54dfb77697d928f4bf05f2634fa40cc2e71ebfad",
        "ea48eace33760277ba600c5922cea5f8f8065b9f4eb0f21b8d85d9ae8b50865c",
        "e7ed0165dd7d4a831a40c905d11a80b8caa7c4133ad5da56e7be7f355d802498",
    }),
    # QIDI Smart 5 firmware 01.01.02.01
    "6beea0a13cc7448c7f6ab8c345915f22e6d5c04c917a66478d6e43b1ceecd6bf": frozenset({
        "a80568ec0deda5628dcfca3d0b1a5b95087dbf3b4e48f69ef2bc0b0548beb271",
        "6f4909dbb100eee62ba0288259711d40e842050cef54f5e3d908eb1215e8b7ae",
        "28d91c938a0680dedaecfde16caa588debb0f8bf44e93e84d31a8b41e70b5f14",
        "223e527898650d7cb462d18e92bfc1aea7acd1397eb59fd643c68584c21ac9f8",
        "5d37af608d72a372ac813d46836b3897e2b7c715ec6b28d41d3eaecd89283e2e",
        "a8ac743886d5da5928aa8f9ec51bd2628290910dc5fca4bb36cf2872dfa21284",
        "fc5b94b3a4e6c6f62f08ae0556403e9a7eaeb82723ef69632ea9102ee67c9224",
        "2ca522f96c95f2dd2836024f09fb267065d0da21be05161495b855f12808958c",
        "3d72962950483e8484204b96db04f0e2c47c90190e94de128e59321e744a8883",
        "ca0b9d53cc2fcdd712d87e8982c7f3261e2e4ea063f1b40033d7a6d152d6bf13",
        "07be7469e3a3aff068784070188838626ec2754b3b5ecadc667052f3925fd0a1",
        "799383efe3f1ea32cd4384fa27eb7d96b17d3f5d591e54157ee4619f2da22a1b",
        "3dcbf061ba26045022aaf3c3e3f2239feb4b4bc4b30bf0103ab8250d62b8858b",
        "69173cefdf2791d328353a215a3214ec99493a09f5d5953fc5fa34c2c01dcbfa",
        "5f00200ad708916bfaa939be5e746d43e39e852db6cf19b2178956f0af94afb6",
        "02b2659da7c0e98a62147c09ba2a8c55a87b42a7e460ef2540c2af066568bd28",
    }),
    # QIDI Q2 firmware 01.01.03.04
    "17f28862359a06855fee1f3e542b335663e162d799153f9086f4c1cc366582d0": frozenset({
        "32834f8cfec5f671307a825ce499512a270074c17e82e1b9c80b904663c76d2a",
        "cb5137ae60b8a48a4394932ad1d8387e66bbf5eb3a2cc9c49d60568bee5c76b9",
        "b9222c3500f7f38bedc9411164389ff4e8c664c34c955b5610562d61e375ca68",
        "dc787fa9790b87f188b4b8b099f63cb4c1767e2e52ac41e81f00557333585f10",
        "26158702b9d0f597bafa5b420f644ff4452841a7283c9205e6878556afe81696",
        "254972175dde3fe31d9fb0d27808f72f5f540f293d8c1bb329deb20cf016c37b",
        "fad4eebaba89592547018a1a72fa922d5cfbd02ad410a43bed8cf315f9696c6e",
        "188bd9aebb92c67968feac5c9fb7c0e90406f932aa7c8d3c35a78cc61c57b912",
    }),
    # QIDI Q2C firmware 01.01.03.04
    "3e7a8df8ffff6508b9d4900f1497c7a7c6ffecf4ea5a6a51b784f94209364a3a": frozenset({
        "99d1ac6a2ea99fa89fe84737de1545f9d37b6b8f33799ea21ceaa5ea1e766779",
        "836951fb6641ec2049dae5fb46bc19c3e9d948f2d39d6d457f6a3568c67874bb",
    }),
}
