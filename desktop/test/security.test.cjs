const test=require('node:test');
const assert=require('node:assert/strict');
const {trustedSender,allowedNavigation}=require('../security.cjs');
test('only same-origin main frame may invoke native access',()=>{
 const mainFrame={url:'http://127.0.0.1:1234/'};
 const contents={mainFrame};
 assert.equal(trustedSender({sender:contents,senderFrame:mainFrame},'http://127.0.0.1:1234',contents),true);
 assert.equal(trustedSender({sender:contents,senderFrame:{url:mainFrame.url}},'http://127.0.0.1:1234',contents),false);
 assert.equal(allowedNavigation('https://example.com','http://127.0.0.1:1234'),false);
 assert.equal(allowedNavigation('file:///etc/passwd','http://127.0.0.1:1234'),false);
});
